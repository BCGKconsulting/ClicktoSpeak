# A/B int8_float16 vs float16 (large-v3, beam 5, vad True)

| | int8_float16 | float16 |
|---|---|---|
| ladowanie | 8.4 s | 5.1 s |
| VRAM modelu | +1564 MB | +2984 MB |

| plik | czas int8 | czas fp16 | WER int8 | WER fp16 | interp. int8/fp16 | conf int8/fp16 | slowa rozne |
|---|---|---|---|---|---|---|---|
| pl_long.wav | 7.54 s | 6.2 s | 5.0% | 5.0% | 18/18 | -0.051/-0.051 | 0 |
| en_long.wav | 5.3 s | 5.08 s | 11.7% | 22.7% | 21/17 | -0.076/-0.094 | 16 |
| pl_short.wav | 2.06 s | 1.7 s | 5.0% | 5.0% | 4/4 | -0.041/-0.06 | 0 |
| pl_urzad.wav | 3.17 s | 2.24 s | 20.5% | 20.5% | 4/4 | -0.02/-0.02 | 0 |

## pl_long.wav
- REF : Dzień dobry. W nawiązaniu do naszej rozmowy z zeszłego tygodnia przesyłam krótkie podsumowanie ustaleń. Po pierwsze, projekt umowy ma trafić do działu prawnego do piątku, dwudziestego czwartego października. Po drugie, budżet na pierwszy kwartał nie może przekroczyć stu dwudziestu tysięcy złotych, a każda zmiana wymaga zgody dyrektora. Po trzecie, spotkanie zespołu przenosimy na środę o dziesiątej, w sali konferencyjnej na trzecim piętrze. Pan Kowalski przygotuje prezentację, a pani Nowak zbierze uwagi od pozostałych uczestników. Czy mógłby pan jeszcze sprawdzić, kto odpowiada za archiwizację dokumentów? Moim zdaniem to najważniejsza sprawa, bo bez tego cały harmonogram się rozjedzie. Dziękuję i czekam na odpowiedź.
- INT8: Dzień dobry. W nawiązaniu do naszej rozmowy z zeszłego tygodnia przesyłam krótkie podsumowanie ustaleń. Po pierwsze, projekt umowy ma trafić do działu prawnego do piątku, 24 października. Po drugie, budżet na pierwszy kwartał nie może przekroczyć 120 tysięcy złotych, a każda zmiana wymaga zgody dyrektora. Po trzecie, spotkanie zespołu przenosimy na środę o 10, w sali konferencyjnej na trzecim piętrze. Pan Kowalski przygotuje prezentację, a pani Nowak zbierze uwagi od pozostałych uczestników. Czy mógłby pan jeszcze sprawdzić, kto odpowiada za archiwizację dokumentów? Moim zdaniem to najważniejsza sprawa, bo bez tego cały harmonogram się rozjedzie. Dziękuję i czekam na odpowiedź.
- FP16: Dzień dobry. W nawiązaniu do naszej rozmowy z zeszłego tygodnia przesyłam krótkie podsumowanie ustaleń. Po pierwsze, projekt umowy ma trafić do działu prawnego do piątku, 24 października. Po drugie, budżet na pierwszy kwartał nie może przekroczyć 120 tysięcy złotych, a każda zmiana wymaga zgody dyrektora. Po trzecie, spotkanie zespołu przenosimy na środę o 10, w sali konferencyjnej na trzecim piętrze. Pan Kowalski przygotuje prezentację, a pani Nowak zbierze uwagi od pozostałych uczestników. Czy mógłby pan jeszcze sprawdzić, kto odpowiada za archiwizację dokumentów? Moim zdaniem to najważniejsza sprawa, bo bez tego cały harmonogram się rozjedzie. Dziękuję i czekam na odpowiedź.

## en_long.wav
- REF : Good morning. Following up on our conversation last week, here is a short summary of what we agreed. First, the draft contract should reach the legal department by Friday, the twenty-fourth of October. Second, the budget for the first quarter must not exceed one hundred and twenty thousand dollars, and any change requires the director's approval. Third, the team meeting moves to Wednesday at ten, in the conference room on the third floor. Mister Kowalski will prepare the presentation, and Miss Nowak will collect comments from the other participants. Could you also check who is responsible for archiving the documents? In my opinion that is the most important issue, because without it the whole schedule falls apart. Thank you, and I look forward to your reply.
- INT8: Good morning. Following up on our conversation last week, here is a short summary of what we agreed. First, the draft contract should reach the legal department by Friday, the 24th of October. Second, the budget for the first quarter must not exceed $120,000, and any change requires the director's approval. Third, the team meeting moves to Wednesday at 10, in the conference room Mr. Kowalski will prepare the presentation, and Ms. Nowak will collect comments from the other participants. Could you also check who is responsible for archiving the documents? In my opinion that is the most important issue, because without it the whole schedule falls apart. Thank you, and I look forward to your reply.
- FP16: Good morning. Following up on our conversation last week, here is a short summary of what we agreed. First, the draft contract should reach the legal department by Friday, the 24th of October. Second, the budget for the first quarter must not exceed $120,000, and any change requires the director's approval. Third, the team meeting moves to Wednesday at 10, in the conference room Could you also check who is responsible for archiving the documents? In my opinion that is the most important issue, because without it the whole schedule falls apart. Thank you, and I look forward to your reply.
  - roznica: int8 'mr kowalski will prepare the presentation and ms nowak will collect comments from the other participants' | fp16 ''

## pl_short.wav
- REF : Proszę przypomnieć mi jutro o dziewiątej, żebym wysłał raport kwartalny do księgowości. Załącznik jest już gotowy, brakuje tylko podpisu kierownika.
- INT8: Proszę przypomnieć mi jutro o 9, żebym wysłał raport kwartalny do księgowości. Załącznik jest już gotowy, brakuje tylko podpisu kierownika.
- FP16: Proszę przypomnieć mi jutro o 9, żebym wysłał raport kwartalny do księgowości. Załącznik jest już gotowy, brakuje tylko podpisu kierownika.

## pl_urzad.wav
- REF : Zgodnie z artykułem trzydziestym ósmym ustawy o finansach publicznych, jednostka budżetowa rozlicza dotację celową w terminie trzydziestu dni. Kwota dwadzieścia trzy tysiące pięćset złotych została przekazana na rachunek gminy Wzorcowo. Proszę zweryfikować numer identyfikacyjny kontrahenta oraz datę wpływu środków.
- INT8: Zgodnie z artykułem 38 ustawy o finansach publicznych, jednostka budżetowa rozlicza dotację celową w terminie 30 dni. Kwota 23 500 zł została przekazana na rachunek gminy Wzorcowo. Proszę zweryfikować numer identyfikacyjny kontrahenta oraz datę wpływu środków.
- FP16: Zgodnie z artykułem 38 ustawy o finansach publicznych, jednostka budżetowa rozlicza dotację celową w terminie 30 dni. Kwota 23 500 zł została przekazana na rachunek gminy Wzorcowo. Proszę zweryfikować numer identyfikacyjny kontrahenta oraz datę wpływu środków.

Uwaga: nazwa miejscowości w polskim zdaniu testowym została po pomiarze zamieniona na fikcyjną (bez wpływu na wyniki).
