# Opens the generated .docx in Word (hidden), refreshes the table of contents and saves.
# Optional: -Pdf exports a PDF next to the .docx as well.
# Close the document in Word before running this.
param([switch]$Pdf)
$doc = Resolve-Path (Join-Path $PSScriptRoot "..\EX2_submission.docx")
$word = New-Object -ComObject Word.Application
$word.Visible = $false
try {
    $d = $word.Documents.Open($doc.Path)
    $d.TablesOfContents | ForEach-Object { $_.Update() }
    $d.Save()
    if ($Pdf) { $d.SaveAs2(($doc.Path -replace '\.docx$', '.pdf'), 17) }
    "pages: " + $d.ComputeStatistics(2)
    $d.Close()
} finally {
    $word.Quit()
}
