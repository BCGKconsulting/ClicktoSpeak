param([string]$Dir)
Add-Type -AssemblyName System.Speech
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$jobs = @(
  @{ txt='ref_vocab_pl.txt'; wav='vocab_pl.wav'; voice='Microsoft Paulina Desktop' },
  @{ txt='ref_vocab_en.txt'; wav='vocab_en.wav'; voice='Microsoft Zira Desktop' }
)
foreach ($j in $jobs) {
  $text = Get-Content (Join-Path $Dir $j.txt) -Raw -Encoding UTF8
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $s.SelectVoice($j.voice); $s.Rate = 0
  $s.SetOutputToWaveFile((Join-Path $Dir $j.wav), $fmt)
  $s.Speak($text.Trim()); $s.Dispose()
  $len = (Get-Item (Join-Path $Dir $j.wav)).Length
  "{0}: {1:N1} s" -f $j.wav, (($len - 44) / 32000.0)
}
