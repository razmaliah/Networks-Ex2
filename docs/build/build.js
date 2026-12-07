// Builds the EX2 submission document (Hebrew, RTL) as a .docx.
// Usage (from docs/build):  node build.js [out.docx] [images-dir]
// Defaults: ../EX2_submission.docx and ./images. See README.md here.
const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, Table, TableRow, TableCell,
  WidthType, ShadingType, BorderStyle, LevelFormat, PageBreak, TableOfContents, ImageRun, AlignmentType,
} = require("docx");
const path = require("path");
const MEDIA = process.argv[3] || path.join(__dirname, "images");

const OUT = process.argv[2] || path.join(__dirname, "..", "EX2_submission.docx");
const FONT = { ascii: "Arial", hAnsi: "Arial", cs: "Arial", eastAsia: "Arial" };
const GRAY = "666666";
const TABLE_W = 9026; // A4 width (11906) minus 2 x 1440 margins

// ---------- helpers -------------------------------------------------------
// Every run used to be rightToLeft, which makes Word reorder code inside it
// ("1/0" -> "/01", "2 +" -> "+ 2"). run() now splits mixed text the way Word
// does when you type: Hebrew in RTL runs, code / English in LTR runs.
const LRM = String.fromCharCode(0x200E); // strong LTR mark, for runs with no Latin letter
const HEB = /[֐-׿]/;
const STRONG_L = /[A-Za-z0-9]/;
const OPS = "+-*/=<>%";
const rtlRun = (text, o) => new TextRun({ text, rightToLeft: true, font: FONT, ...o });
const L = (text, o = {}) => new TextRun({
  text: /[A-Za-z]/.test(text) ? text : LRM + text + LRM, rightToLeft: false, font: FONT, ...o,
});
const count = (s, ch) => s.split(ch).length - 1;

function run(text, o = {}) {
  if (!HEB.test(text)) return [L(text, o)];
  const out = [];
  let i = 0, rtlStart = 0;
  while (i < text.length) {
    if (!STRONG_L.test(text[i])) { i++; continue; }
    // an LTR segment: from this letter/digit up to the last letter/digit before the next Hebrew letter
    let s = i, e = i + 1, j = i + 1;
    while (j < text.length && !HEB.test(text[j])) { if (STRONG_L.test(text[j])) e = j + 1; j++; }
    // pull in brackets / quotes that belong to the expression
    for (const [op, cl] of [["(", ")"], ["[", "]"], ["{", "}"]]) {
      while (e < j && text[e] === cl && count(text.slice(s, e), op) > count(text.slice(s, e), cl)) e++;
      while (s > rtlStart && text[s - 1] === op && count(text.slice(s, e), cl) > count(text.slice(s, e), op)) s--;
    }
    if (count(text.slice(s, e), '"') % 2 === 1) { if (text[e] === '"') e++; else if (text[s - 1] === '"') s--; }
    if (text[s - 1] === "." && s - 1 >= rtlStart && (s - 2 < 0 || /[\s(]/.test(text[s - 2]))) s--; // dotfiles like .env
    while (text.startsWith("()", e)) e += 2; // close() keeps its parentheses
    // trailing operators, e.g. the "+" in "2 +"
    const tail = text.slice(e, j).replace(/\s+$/, "");
    if (tail && [...tail].every((c) => c === " " || OPS.includes(c))) e += tail.length;
    if (s > rtlStart) out.push(rtlRun(text.slice(rtlStart, s), o));
    out.push(L(text.slice(s, e), o));
    rtlStart = i = e;
  }
  if (rtlStart < text.length) out.push(rtlRun(text.slice(rtlStart), o));
  return out;
}

function P(content, o = {}) {
  const children = [].concat(content).flatMap((c) => (typeof c === "string" ? run(c) : c));
  return new Paragraph({ bidirectional: true, spacing: { after: 120 }, children, ...o });
}
const B = (text) => run(text, { bold: true, boldComplexScript: true });

const H1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, bidirectional: true, children: run(t) });
const H2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, bidirectional: true, children: run(t) });

const bullet = (content) => P(content, { numbering: { reference: "bullets", level: 0 } });
const step = (content, ref) => P(content, { numbering: { reference: ref, level: 0 } });

// gray italic placeholder for text the students write themselves
const TODO = (t) => P([run(`[${t}]`, { italics: true, italicsComplexScript: true, color: GRAY })]);

// framed box where a screenshot goes
function SHOT(t) {
  const border = { style: BorderStyle.DASHED, size: 6, color: "2E75B6", space: 6 };
  return new Paragraph({
    bidirectional: true,
    spacing: { before: 120, after: 200 },
    border: { top: border, bottom: border, left: border, right: border },
    shading: { type: ShadingType.CLEAR, fill: "EAF2FA", color: "auto" },
    children: [run("📸 צילום מסך: ", { bold: true, boldComplexScript: true, color: "2E75B6" }), run(t, { color: "1F3864" })].flat(),
  });
}


// a screenshot that is already available: caption + the image itself
function IMG(caption, file) {
  const data = fs.readFileSync(path.join(MEDIA, file));
  const w = data.readUInt32BE(16), h = data.readUInt32BE(20);   // PNG IHDR
  const maxW = 560;                                             // px, fits the text width
  const width = Math.min(maxW, w), height = Math.round(h * width / w);
  return [
    new Paragraph({ bidirectional: true, keepNext: true, spacing: { before: 160, after: 60 },
      children: [run("📸 ", { color: "2E75B6" }), ...[].concat(caption).map((c) => {
        const o = { bold: true, boldComplexScript: true, color: "1F3864" };
        return typeof c === "string" ? run(c, o) : L(c.ltr, o);
      })].flat() }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 },
      children: [new ImageRun({ type: "png", data, transformation: { width, height } })] }),
  ];
}

function table(headers, rows, widths) {
  const border = { style: BorderStyle.SINGLE, size: 4, color: "BFBFBF" };
  const borders = { top: border, bottom: border, left: border, right: border };
  const cell = (text, i, header) => new TableCell({
    width: { size: widths[i], type: WidthType.DXA },
    borders,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    shading: header ? { type: ShadingType.CLEAR, fill: "DCE6F1", color: "auto" } : undefined,
    children: [P(header ? [B(text)] : (typeof text === "string" && text.startsWith("[")
      ? [run(text, { italics: true, italicsComplexScript: true, color: GRAY })] : text),
      { spacing: { after: 0 } })],
  });
  return new Table({
    visuallyRightToLeft: true,
    width: { size: TABLE_W, type: WidthType.DXA },
    columnWidths: widths,
    rows: [
      new TableRow({ tableHeader: true, children: headers.map((h, i) => cell(h, i, true)) }),
      ...rows.map((r) => new TableRow({ children: r.map((c, i) => cell(c, i, false)) })),
    ],
  });
}
const gap = () => P("");
const pageBreak = () => new Paragraph({ children: [new PageBreak()] });

// numbered lists: one reference per list so numbering restarts
const numRefs = ["s1", "s2", "s3"];
const numbering = {
  config: [
    { reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: "start",
        style: { paragraph: { indent: { left: 0, right: 360, hanging: 360 } } } }] },
    ...numRefs.map((reference) => ({ reference, levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.",
        alignment: "start", style: { paragraph: { indent: { left: 0, right: 360, hanging: 360 } } } }] })),
  ],
};

// ---------- content -------------------------------------------------------
const W3 = [2200, 3200, 3626];
const W2 = [3000, 6026];

const body = [
  new Paragraph({ heading: HeadingLevel.TITLE, bidirectional: true, children: run("מטלה 2 – מעבדת שכבת האפליקציה") }),
  P([run("רשתות תקשורת · אוניברסיטת אריאל", { color: GRAY })]),
  P([B("מגישים: "), run("[שם + ת\"ז]", { italics: true, color: GRAY }), run("   ·   "), run("[שם + ת\"ז]", { italics: true, color: GRAY })]),
  P([B("ריפו: "), run("https://github.com/razmaliah/Networks-Ex2")]),
  new TableOfContents("תוכן עניינים", { hyperlink: true, headingStyleRange: "1-2" }),
  P([run("(לעדכון תוכן העניינים: קליק ימני עליו ← Update Field)", { italics: true, color: GRAY })]),
  pageBreak(),

  // ---------------------------------------------------------------- Part A
  H1("חלק א: מערכת בשכבת האפליקציה"),
  H2("1. מבנה המערכת"),
  P("שלושה רכיבים שמדברים ביניהם ב-JSON מעל TCP. הלקוח לא יודע אם הוא מדבר עם השרת או עם הפרוקסי – שניהם מדברים באותו פרוטוקול."),
  new Paragraph({ spacing: { after: 120 }, children: [new TextRun({ text: "client  →  proxy (port 5554, LRU cache)  →  server (port 5555, calc + gpt)", bold: true, font: FONT })] }),
  bullet([B("לקוח (client.py): "), run("בונה בקשת JSON לפי מה שהמשתמש בחר בתפריט, שולח אותה על חיבור TCP אחד שנשאר פתוח לכל הבקשות, ומדפיס את התשובה. הוא מתחבר לפורט שקיבל, ולא יודע אם בצד השני יש שרת או פרוקסי.")]),
  bullet([B("שרת (server.py): "), run("מאזין בפורט 5555 ופותח thread לכל לקוח. בודק שהבקשה תקינה, מחשב ביטוי חשבוני או לוגי בצורה בטוחה עם ast (בלי eval), או עונה לבקשת gpt. יש לו גם מטמון משלו, ולכן בתשובה יש meta.from_cache.")]),
  bullet([B("פרוקסי (proxy.py): "), run("מאזין בפורט 5554 ופותח thread לכל לקוח. לכל בקשה הוא בודק קודם את מטמון ה-LRU שלו: ב-hit הוא עונה בעצמו, וב-miss הוא מעביר את הבקשה לשרת, שומר את התשובה ומחזיר אותה. בכל תשובה הוא מוסיף meta.proxy_cache.")]),

  H2("2. מה קיבלנו בשלד ומה השלמנו"),
  table(["קובץ", "ניתן בשלד", "מה השלמנו / שינינו"], [
    ["framing.py", "לא קיים", "קובץ חדש: send_json / recv_line משותפים לשלושת הרכיבים"],
    ["server.py", "מטמון LRU, חישוב חשבוני בטוח עם ast, GPT stub, ניתוב בקשות, לולאת accept",
      "חיבור רציף, טיפול בשגיאות, השוואות (כולל שרשור) ו-and/or/not, החזרת בוליאני כ-true/false, מגבלות על ביטויים, Ctrl+C ב-Windows"],
    ["client.py", "בניית בקשות, ביטויים מוכנים, טקסט התפריט, קריאת ארגומנטים",
      "request(), close() עם FIN, תפריט אינטראקטיבי על חיבור אחד"],
    ["proxy.py", "קריאת ארגומנטים, socket מאזין, thread לכל לקוח",
      "מפתח מטמון, מטמון LRU, העברה לשרת, לוגיקת hit / miss / bypass / שרת לא זמין"],
    ["protocol.md", "לא קיים", "תיעוד מלא של הפרוטוקול"],
  ], W3),
  gap(),

  H2("3. הפרוטוקול ומנגנון ה-framing"),
  P("התיאור המלא נמצא ב-protocol.md. כאן מסבירים את העיקר ואת הסיבות לבחירות."),
  P([B("דוגמת בקשה ותשובה:")]),
  P([run('{"mode": "calc", "data": {"expr": "1 < 2"}, "options": {"cache": true}}', { font: { ascii: "Consolas", hAnsi: "Consolas" }, size: 18 })]),
  P([run('{"ok": true, "result": true, "meta": {"from_cache": false, "took_ms": 0}}', { font: { ascii: "Consolas", hAnsi: "Consolas" }, size: 18 })]),
  P("למה צריך framing: TCP מעביר זרם של בתים, בלי גבולות בין הודעות. מה ששלחנו ב-send אחד יכול להגיע בכמה קריאות recv, ושתי הודעות יכולות להגיע יחד בקריאת recv אחת. לכן צריך כלל שאומר איפה הודעה נגמרת. הפונקציה recv_line ב-framing.py צוברת בתים בחוצץ עד שהיא מוצאת \\n, מחזירה את ההודעה, ושומרת את מה שנשאר בחוצץ להודעה הבאה."),
  P("למה בחרנו בתו \\n כסימן לסוף הודעה: json.dumps בלי indent אף פעם לא מוציא ירידת שורה אמיתית, כי ירידת שורה בתוך מחרוזת נכתבת כ-\\n מילולי. לכן התו לא יכול להופיע באמצע הודעה. היתרון לעומת קידומת אורך הוא פשטות ונוחות לדיבוג: כל הודעה היא שורה, וכך רואים אותה גם ב-Follow TCP Stream. החיסרון הוא שצריך לסרוק את הבתים כדי למצוא את סוף ההודעה, ולכן הגבלנו הודעה ל-1 MiB כדי שלקוח ששולח בלי \\n לא ימלא את הזיכרון."),
  P(["תשובת שגיאה היא ", L("{\"ok\": false, \"error\": \"...\"}"), ", וההודעה מתחילה בקידומת קבועה שמתארת את סוג השגיאה, למשל Bad request או Bad expression (הטבלה המלאה ב-protocol.md). אחרי שגיאה החיבור נשאר פתוח. החריג היחיד הוא הודעה גדולה מדי: אחריה השרת סוגר את החיבור. ביטוי לוגי או השוואה מחזירים בוליאני של JSON (true / false), כמו בדוגמה למעלה, וביטוי חשבוני מחזיר מספר עשרוני (למשל sqrt(16) מחזיר 4.0)."]),

  H2("4. החלטות תכנון"),
  table(["נושא", "ההחלטה שלנו", "למה"], [
    ["תוצאה בוליאנית", "JSON true / false", "ל-JSON יש טיפוס בוליאני. אם היינו מחזירים 1.0 או 0.0, הלקוח לא היה יכול להבדיל בין תוצאה של השוואה לבין מספר."],
    ["and / or", "עוצרים מוקדם, אבל תמיד מחזירים בוליאני (1 and 2 → true)", "עצירה מוקדמת כמו ב-Python: 0 and 1/0 מחזיר false ולא נכשל בחלוקה באפס. מצד שני, ביטוי לוגי תמיד מחזיר true / false, ולא ערך כמו 2 (שזה מה ש-Python מחזיר עבור 1 and 2)."],
    ["מפתח המטמון", "mode + data (בלי options), עם sort_keys", "options לא משנה את התוצאה, רק אם להשתמש במטמון. ל-mode ול-data זהים יש אותה תשובה. sort_keys מבטיח שאותה בקשה, עם סדר שדות שונה, תקבל אותו מפתח."],
    ["options.cache = false", "לא קוראים מהמטמון ולא שומרים בו (bypass)", "הלקוח ביקש במפורש תשובה טרייה. bypass גם לא כותב למטמון, כך שבקשה כזו לא משנה את מה שכבר שמור בו."],
    ["מה נשמר במטמון", "רק תשובות ok = true", "שגיאה יכולה להיות זמנית (שרת לא זמין, Internal error), ולא נרצה להמשיך להחזיר אותה מהמטמון. זה גם חוסך מקום במטמון המוגבל."],
    ["סימון hit", "הפרוקסי מוסיף meta.proxy_cache = hit / miss / bypass", "אפשר לראות מאיפה הגיעה התשובה בלי Wireshark. זה לא שובר את הפרוטוקול, כי meta הוא שדה קיים והלקוח מתעלם משדות שהוא לא מכיר."],
    ["JSON לא תקין בפרוקסי", "הפרוקסי עונה בעצמו, בלי לפנות לשרת", "בלי לפענח את ה-JSON אי אפשר לחשב מפתח מטמון, ואין טעם להעביר לשרת בקשה שבטוח תיכשל. הפרוקסי עונה באותו פורמט שגיאה כמו השרת."],
    ["חיבור פרוקסי ← שרת", "חיבור TCP חדש לכל miss", "פשוט ובטוח עם threads: לכל miss יש חיבור משלו, ואין צורך לסנכרן חיבור משותף. המחיר הוא לחיצת יד בכל miss, שעל localhost לוקחת זמן זניח (כל החיבור בתרחיש 2 לקח כ-0.02 שנ'). בנוסף, ב-Wireshark רואים כל miss כחיבור נפרד."],
    ["מדיניות פינוי", "LRU", "המטמון מוגבל בגודל (64 רשומות). בקשה שהשתמשו בה לאחרונה כנראה תחזור שוב. OrderedDict נותן move_to_end ו-popitem ב-O(1)."],
  ], W3),
  gap(),

  H2("5. איך המטמון עובד: Cache Hit ו-Cache Miss"),
  P([B("Cache Miss:")]),
  ...IMG("תרשים Cache Miss", "diag_miss.png"),
  P("הפרוקסי מחשב מפתח מתוך mode ו-data ולא מוצא אותו במטמון. הוא פותח חיבור TCP חדש לשרת, שולח את אותה בקשה כשורת JSON אחת, מקבל תשובה וסוגר את החיבור. אם התשובה היא ok: true הוא שומר אותה במטמון. אחר כך הוא מחזיר אותה ללקוח עם proxy_cache: miss. זה בדיוק הרצף שרואים ב-Wireshark בתרחיש 2, חבילות 4–17."),
  P([B("Cache Hit:")]),
  ...IMG("תרשים Cache Hit", "diag_hit.png"),
  P("אותה בקשה בדיוק מגיעה שוב, והמפתח נמצא במטמון. הפרוקסי מחזיר עותק של התשובה השמורה עם proxy_cache: hit, ולא שולח לשרת אף חבילה. הרשומה עוברת לסוף ה-LRU, כלומר עכשיו היא \"הכי חדשה\" ותפונה אחרונה. בתרחיש 2 זה ארבע חבילות בלבד, כולן בפורט 5554."),
  P([B("שרת לא זמין (miss כשהשרת כבוי):")]),
  ...IMG("תרשים – miss כשהשרת כבוי", "diag_down.png"),
  P("הבקשה לא במטמון, אז הפרוקסי חייב לפנות לשרת. אבל אף תהליך לא מאזין בפורט 5555, ולכן כל SYN נענה ב-RST. Windows מנסה עוד 4 פעמים, ואז connect נכשל ב-ConnectionRefusedError. הפרוקסי תופס את השגיאה, לא שומר כלום במטמון, ומחזיר ללקוח Server unavailable. החיבור בין הלקוח לפרוקסי נשאר פתוח, ובקשות שנמצאות במטמון ימשיכו לקבל תשובה (תרחיש 3)."),

  H2("6. הרצה ובדיקות"),
  ...IMG(["הרצת הבדיקות: ", { ltr: "py -m pytest tests/ -q" }, " – 7 passed"], "a_pytest.png"),
  P(["כל 7 הבדיקות עברו. הבדיקות מרימות שרת ופרוקסי אמיתיים ושולחות אליהם בקשות. השורות מעל התוצאה הן ההדפסות של השרת והפרוקסי בזמן הבדיקות, ולמשל בשורה ", L("hits=1, misses=2"), " רואים את בדיקת הפרוקסי: hit אחד ושני miss."]),
  ...IMG(["הלקוח האינטראקטיבי – התפריט, וביטוי חשבוני מוכן: ", { ltr: "1+2*3" }], "a_client1.png"),
  ...IMG(["ביטוי לוגי ", { ltr: "1 < 2 and 3 >= 4" }, " ובקשת GPT"], "a_client2.png"),
  P(["הלקוח מציג תפריט, ושלוש הבקשות נשלחו על אותו חיבור. הביטוי ", L("1+2*3"), " מחזיר 7.0: כפל לפני חיבור, ותוצאה חשבונית מוחזרת כמספר עשרוני. הביטוי ", L("1 < 2 and 3 >= 4"), " מחזיר false, כלומר בוליאני של JSON ולא 0. בקשת gpt מחזירה את התשובה ", L("[GPT-STUB] Received a prompt of 5 characters"), " מה-stub שהיה בשלד, כי לא חיברנו מודל אמיתי ואין לנו מפתח API. בכל התשובות from_cache: false, כי כל בקשה נשלחה פעם ראשונה."]),
  ...IMG(["שגיאה – ביטוי לא חוקי: ", { ltr: "2 +" }], "a_err_syntax.png"),
  ...IMG(["שגיאה – חלוקה באפס: ", { ltr: "1/0" }], "a_err_div0.png"),
  ...IMG(["שגיאה – שורש של מספר שלילי: ", { ltr: "sqrt(-1)" }], "a_err_sqrt.png"),
  P(["שלושת הביטויים לא חוקיים, ובכל אחד השרת מחזיר ok: false והודעה שמתחילה ב-Bad expression. בביטוי ", L("2 +"), " חסר מספר אחרי הפלוס, ולכן ast לא מצליח לפענח אותו (invalid syntax). בביטוי ", L("1/0"), " יש חלוקה באפס. לביטוי ", L("sqrt(-1)"), " אין שורש ממשי, כי המספר שלילי. השרת תופס כל שגיאה כזו ומחזיר תשובה מסודרת, בלי לקרוס ובלי לסגור את החיבור: מיד אחרי כל שגיאה הלקוח חוזר לתפריט ויכול לשלוח בקשה נוספת על אותו חיבור. שגיאות לא נשמרות במטמון."]),
  pageBreak(),

  // ---------------------------------------------------------------- Part B
  H1("חלק ב: הקלטת התעבורה"),
  H2("7. הגדרת ההקלטה"),
  bullet("ממשק: Adapter for loopback traffic capture (התעבורה רצה על localhost)."),
  bullet("פילטר בתרחיש 1: tcp.port == 5555"),
  bullet("פילטר בתרחישים 2–3: tcp.port == 5554 || tcp.port == 5555"),
  bullet("בין תרחיש לתרחיש השרת והפרוקסי הופעלו מחדש, כדי שכל תרחיש יתחיל עם מטמון ריק."),

  H2("8. תרחיש ראשון: שרת בלבד"),
  P([B("קובץ: "), run("captures/scenario1_server_only.pcapng")]),
  P([B("מה עשינו:")]),
  step("הפעלנו את השרת על פורט 5555 והתחלנו הקלטה (פילטר tcp.port == 5555).", "s1"),
  step("לקוח אינטראקטיבי שלח על חיבור אחד: sqrt(16), שוב sqrt(16), ואז sqrt(25).", "s1"),
  step("יצאנו מהלקוח (q) ועצרנו את ההקלטה.", "s1"),
  ...IMG("Wireshark – לחיצת היד: SYN, SYN-ACK, ACK בין פורט 51556 של הלקוח לפורט 5555 של השרת", "image1.png"),
  P("בכל ההקלטה נפתח חיבור TCP אחד בלבד (tcp.stream 0): לחיצת יד משולשת בחבילות 1–3, ושלוש הבקשות עוברות על אותו חיבור. זה בגלל שהחיבור בפרוטוקול שלנו קבוע (persistent): הלקוח פותח חיבור פעם אחת ושולח עליו בקשה אחרי בקשה. החיבור נסגר רק כשיצאנו מהלקוח: הלקוח שולח FIN (חבילה 16), השרת מאשר ושולח FIN משלו (חבילות 17–18), והלקוח מאשר (חבילה 19)."),,
  ...IMG("בקשה 1 – sqrt(16): התשובה עם from_cache: false", "image2.png"),
  ...IMG("בקשה 2 – sqrt(16) שוב: התשובה עם from_cache: true (מהמטמון של השרת)", "image4.png"),
  P("גם לשרת יש מטמון משלו. בבקשה הראשונה השרת חישב את sqrt(16) ושמר את התוצאה. בבקשה השנייה מגיעה בדיוק אותה בקשה (אותו mode ואותו data), ולכן השרת מחזיר את התוצאה השמורה בלי לחשב שוב, ומסמן from_cache: true. אפשר לראות את זה גם בגודל החבילות: התשובה הראשונה היא 73 בתים והשנייה 72 בתים, כי המילה true קצרה בתו אחד מ-false."),,
  ...IMG("בקשה 3 – sqrt(25): בקשה חדשה, from_cache: false", "image3.png"),
  ...IMG("Follow TCP Stream – 3 בקשות (אדום) ו-3 תשובות (כחול), כל הודעה בשורה; בתשובה השנייה from_cache: true", "s1_follow.png"),
  P("נשלחו 3 בקשות (באדום, מהלקוח) וחזרו 3 תשובות (בכחול, מהשרת), ו-Wireshark מסכם: 3 client pkts, 3 server pkts. כל הודעה היא אובייקט JSON אחד שמסתיים בתו שורה חדשה (\\n), ולכן כל הודעה מופיעה בשורה משלה. כל תשובה מגיעה מיד אחרי הבקשה שלה: הבקשות בחבילות 4, 8 ו-12 (75 בתים כל אחת), והתשובות בחבילות 6, 10 ו-14. כל הודעה נכנסה בסגמנט TCP אחד, אבל הקוד לא מניח את זה: recv_line קורא עד שהוא מוצא \\n."),,
  ...IMG("חלון השרת – connection closed (3 request(s) served), ואחר כך הפעלה מחדש לקראת תרחיש 2", "image6.png"),
  P("השרת מדפיס כשהחיבור נסגר: closed (3 request(s) served). זה מתאים למה שראינו ב-Wireshark: חיבור אחד, ועליו שלוש בקשות. אחר כך הפעלנו את השרת מחדש, כדי שתרחיש 2 יתחיל עם מטמון ריק."),,

  H2("9. תרחיש שני: שרת ופרוקסי"),
  P([B("קובץ: "), run("captures/scenario2_with_proxy.pcapng")]),
  P([B("מה עשינו:")]),
  step("הפעלנו מחדש את השרת (5555), הפעלנו פרוקסי (5554), והתחלנו הקלטה עם הפילטר tcp.port == 5554 || tcp.port == 5555.", "s2"),
  step("לקוח מול הפרוקסי שלח: sqrt(16), שוב sqrt(16), ואז sqrt(25).", "s2"),
  step("יצאנו מהלקוח ועצרנו את ההקלטה.", "s2"),
  ...IMG("הפרוקסי עולה: מאזין בפורט 5554 ומעביר לשרת בפורט 5555", "image5.png"),
  ...IMG("Wireshark מוכן להקלטה עם הפילטר של שני הפורטים", "image7.png"),
  ...IMG("בקשה 1 – sqrt(16): proxy_cache: miss (הפרוקסי העביר לשרת)", "image9.png"),
  ...IMG("בקשה 2 – sqrt(16) שוב: proxy_cache: hit (הפרוקסי ענה מהמטמון)", "image8.png"),
  ...IMG("בקשה 3 – sqrt(25): proxy_cache: miss", "image12.png"),
  ...IMG("Wireshark – ב-miss יש חיבור לפורט 5555 (SYN … FIN), וב-hit (זמן 150) יש חבילות רק בפורט 5554", "image11.png"),
  P("בבקשה הראשונה (miss), מיד אחרי שהבקשה מגיעה לפורט 5554 (חבילה 4) הפרוקסי פותח חיבור חדש לפורט 5555 (SYN בחבילה 6), שולח את הבקשה, מקבל תשובה וסוגר את החיבור (FIN בחבילות 13–16). רק אחר כך התשובה חוזרת ללקוח (חבילה 17). בבקשה השנייה (hit, זמן 63.9 שנ', חבילות 19–22) יש רק ארבע חבילות, כולן בפורט 5554: בקשה, ACK, תשובה, ACK. אין אף חבילה בפורט 5555, כלומר הפרוקסי ענה מהמטמון ולא פנה לשרת. בבקשה השלישית (miss, זמן 150.6) שוב רואים חיבור חדש לשרת (חבילות 25–35)."),,
  ...IMG("Statistics → Conversations → TCP: חיבור אחד לקוח↔פרוקסי (5554) ורק שני חיבורים פרוקסי↔שרת (5555) – ה-hit לא פתח חיבור", "s2_conversations.png"),
  P("נשלחו 3 בקשות, אבל רק 2 מהן היו miss: sqrt(16) בפעם הראשונה ו-sqrt(25). בכל miss הפרוקסי פותח חיבור חדש לשרת וסוגר אותו אחרי התשובה, ולכן יש 2 חיבורים לפורט 5555 (stream 1 ו-stream 2, 11 חבילות כל אחד). בקשת ה-hit נענתה מהמטמון ולא פתחה חיבור. מצד הלקוח יש חיבור אחד בלבד לפרוקסי (stream 0, 19 חבילות), כי גם הוא חיבור קבוע."),,
  ...IMG("פלט חלון הפרוקסי – MISS, HIT, MISS והמונים", "image13.png"),
  P("הפרוקסי מדפיס לכל בקשה אם היא MISS או HIT, יחד עם מפתח המטמון (mode ו-data). אחרי ה-HIT רואים את המונים hits=1, misses=1. בבקשה השלישית MISS נוסף, ולכן בסוף יש hit אחד ושני miss, בדיוק כמו ב-Wireshark. ב-JSON שהלקוח מקבל אפשר לראות את זה גם בשדה meta.proxy_cache, ומכאן ההבדל בגודל התשובות ללקוח: 96 בתים ב-miss ו-95 ב-hit."),

  H2("10. תרחיש שלישי: כיבוי השרת"),
  P([B("קובץ: "), run("captures/scenario3_server_down.pcapng")]),
  P([B("מה עשינו:")]),
  step("הפעלנו מחדש שרת ופרוקסי, התחלנו הקלטה, ושלחנו sqrt(16) (miss – נשמר במטמון).", "s3"),
  step("כיבינו את השרת (Ctrl+C).", "s3"),
  step("שלחנו שוב sqrt(16) – התשובה חזרה מהמטמון.", "s3"),
  step("שלחנו sqrt(25) – בקשה שלא במטמון.", "s3"),
  ...IMG("בקשה 1 – sqrt(16): proxy_cache: miss, התשובה נשמרת במטמון של הפרוקסי", "image14.png"),
  ...IMG("חלון השרת אחרי Ctrl+C – shutting down (החיבור האחרון 58904 הוא ה-miss של תרחיש 3)", "image15.png"),
  ...IMG("בקשה 2 – sqrt(16) כשהשרת כבוי: proxy_cache: hit", "image16.png"),
  P("התשובה ל-sqrt(16) כבר שמורה במטמון של הפרוקסי מהבקשה הראשונה. הפרוקסי מחפש במטמון לפני שהוא פונה לשרת, ולכן הוא מחזיר את התשובה השמורה (proxy_cache: hit) בלי לפתוח חיבור לשרת. בגלל זה לא משנה שהשרת כבוי. ב-Wireshark רואים שוב רק חבילות בפורט 5554 (חבילות 19–22)."),,
  ...IMG("בקשה 3 – sqrt(25): Server unavailable", "image17.png"),
  ...IMG("חלון הפרוקסי – MISS, HIT, MISS ואז ConnectionRefusedError מול השרת", "image18.png"),
  ...IMG("Wireshark: 5 ניסיונות SYN לפורט 5555 שנענים ב-RST (כל ~0.5 שנ'), ואז תשובת השגיאה ללקוח (חבילה 35)", "s3_synrst.png"),
  P("הבקשה sqrt(25) לא נמצאת במטמון, ולכן הפרוקסי מנסה להתחבר לשרת בפורט 5555. אף תהליך לא מאזין בפורט הזה, ולכן מערכת ההפעלה עונה ל-SYN מיד ב-RST, ACK (חבילות 25–26). Windows לא מוותר אחרי הניסיון הראשון: הוא שולח עוד 4 ניסיונות SYN, בערך כל 0.5 שנייה, מאותו פורט מקור (55221). זה גם מה שמסביר את הסימון TCP Port numbers reused. כל הניסיונות נדחים, ואחרי כ-2 שניות (מ-129.99 עד 132.03) הקריאה connect נכשלת ב-ConnectionRefusedError."),
  P("הפרוקסי תופס את השגיאה ולא קורס. הוא שולח ללקוח תשובת שגיאה מסודרת (ok: false, Server unavailable; חבילה 35, 124 בתים). החיבור בין הלקוח לפרוקסי נשאר פתוח, והוא נסגר רק כשיצאנו מהלקוח (FIN בחבילות 37–40)."),,
  pageBreak(),

  // ---------------------------------------------------------------- Part C
  H1("חלק ג: הדשבורד – גרסה 2"),
  H2("11. מה נוסף לעומת גרסה 1"),
  TODO("מה היה בגרסה 1 (טעינת PCAP, ניתוח HTTP, שאלות AI) – וכל זה ממשיך לעבוד"),
  TODO("מה נוסף בגרסה 2"),
  SHOT("הדשבורד – יכולות גרסה 1 עדיין עובדות"),

  H2("12. בחירת Flow"),
  TODO("איך מזהים Flow (למשל 5-tuple) ואיך קובעים מי הלקוח ומי השרת"),
  SHOT("טעינת אחת ההקלטות ובחירת Flow"),
  SHOT("פרטי ה-Flow: כתובות, פורטים, זמן התחלה, זמן סיום, מספר חבילות"),

  H2("13. סט הפיצ'רים הבסיסי"),
  table(["פיצ'ר", "איך חישבנו / ייצוג"], [
    ["גודל 30 החבילות הראשונות", "[...]"],
    ["כיוון כל חבילה", "[למשל 1 = לקוח←שרת, ‎-1 = שרת←לקוח]"],
    ["IAT – זמן בין חבילות", "[...]"],
    ["מספר חבילות בכל כיוון", "[...]"],
    ["סך Bytes בכל כיוון", "[...]"],
    ["משך ה-Flow", "[...]"],
    ["פחות מ-30 חבילות", "[איך טיפלנו בחסר – בצורה עקבית]"],
  ], W2),
  gap(),
  SHOT("הפיצ'רים הבסיסיים בדשבורד עבור Flow מאחת ההקלטות"),

  H2("14. פיצ'רים נוספים"),
  table(["פיצ'ר", "מה הוא מתאר", "למה יכול להיות שימושי לסיווג תעבורה"], [
    ["[...]", "[...]", "[...]"],
    ["[...]", "[...]", "[...]"],
    ["[...]", "[...]", "[...]"],
  ], W3),
  gap(),
  SHOT("הפיצ'רים הנוספים בדשבורד"),
  pageBreak(),

  // ---------------------------------------------------------------- AI + files
  H1("שימוש בכלי AI"),
  P("לפי הנחיות המטלה: הפרומפטים המרכזיים, ואיך בדקנו את התשובות מול הרצה, PCAP או תיעוד."),
  table(["כלי", "הפרומפט המרכזי", "איך בדקנו את התוצאה"], [
    ["[...]", "[...]", "[...]"],
    ["[...]", "[...]", "[...]"],
    ["[...]", "[...]", "[...]"],
  ], W3),
  gap(),

  H1("קבצי ההגשה"),
  bullet("קוד: client.py, server.py, proxy.py, framing.py, tests/"),
  bullet("protocol.md, README.md, requirements.txt, .example.env (בלי .env!)"),
  bullet("3 הקלטות: scenario1_server_only.pcapng, scenario2_with_proxy.pcapng, scenario3_server_down.pcapng"),
  bullet("פרויקט הדשבורד ממטלה 1 בגרסה 2"),
  bullet("המסמך הזה כ-PDF"),
  bullet([run("שם קובץ ה-ZIP: מספרי ת\"ז עם קו תחתון ביניהם, למשל "), new TextRun({ text: "‎123456789_987654321.zip‎", font: FONT })]),
];

const doc = new Document({
  creator: "EX2",
  title: "EX2 – Application Layer Lab",
  styles: {
    default: { document: { run: { font: FONT, size: 22, sizeComplexScript: 22 } } },
    paragraphStyles: [
      { id: "Title", name: "Title", basedOn: "Normal", next: "Normal",
        run: { font: FONT, size: 40, sizeComplexScript: 40, bold: true, boldComplexScript: true, color: "1F3864" },
        paragraph: { bidirectional: true, spacing: { before: 0, after: 160 }, keepNext: true } },
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 32, sizeComplexScript: 32, bold: true, boldComplexScript: true, color: "1F3864" },
        paragraph: { bidirectional: true, spacing: { before: 360, after: 160 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 26, sizeComplexScript: 26, bold: true, boldComplexScript: true, color: "2E75B6" },
        paragraph: { bidirectional: true, spacing: { before: 240, after: 120 }, keepNext: true, outlineLevel: 1 } },
    ],
  },
  numbering,
  sections: [{ properties: { page: { margin: { top: 1440, bottom: 1440, left: 1440, right: 1440 } } }, children: body }],
});

Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(OUT, buf); console.log("wrote", OUT); });
