param([string]$Dir)
Add-Type -AssemblyName System.Speech
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$jobs = @(
  @{ txt='ref_pl_xlong.txt'; wav='pl_xlong.wav'; voice='Microsoft Paulina Desktop' },
  @{ txt='ref_en_xlong.txt'; wav='en_xlong.wav'; voice='Microsoft Zira Desktop' }
)
foreach ($j in $jobs) {
  $text = Get-Content (Join-Path $Dir $j.txt) -Raw -Encoding UTF8
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $s.SelectVoice($j.voice); $s.Rate = 0
  $s.SetOutputToWaveFile((Join-Path $Dir $j.wav), $fmt)
  $s.Speak($text.Trim()); $s.Dispose()
  $len = (Get-Item (Join-Path $Dir $j.wav)).Length
  "{0}: {1:N1} s, {2} slow" -f $j.wav, (($len - 44) / 32000.0), ($text -split '\s+').Count
}
