# Why did my one-second recording become half a second?

[Regression tests](../tests/test_sound.py) · [Français](#fr)

A generated stereo WAV declared 48,000 frames at 48 kHz. After removing half of its audio bytes, the decoder still read 24,000 frames. Earlier versions could save that shorter copy and report identical samples because the comparison started with the same shortened decode.

**Keep the original.** Check the selection in the recording session, export to a new filename and wait for the transfer to finish. Compare the new file’s duration with the session and listen to the ending. If the file came from someone else, ask for a fresh copy and the expected duration. Changing the header cannot restore missing music.

Both conversion paths now check ordinary RIFF/WAVE files before encoding. A declared length beyond the file, an empty data chunk or an incomplete PCM frame stops the export. A clean header alone cannot show that a recording includes the intended ending. For example, a shorter selection can produce a perfectly valid file.

<a id="fr"></a>

## Pourquoi manque-t-il la moitié de mon enregistrement ?

Dans notre essai, le fichier WAV stéréo annonçait 48 000 trames à 48 kHz, soit une seconde. Après suppression de la moitié des données audio, le décodeur lisait encore 24 000 trames. La comparaison pouvait donc indiquer que les échantillons étaient identiques alors que la fin du morceau manquait déjà dans le fichier reçu.

**Conservez l’original.** Vérifiez la sélection dans la session, exportez sous un autre nom et attendez la fin du transfert. Comparez la durée avec celle de la session, puis écoutez la fin. Si une autre personne vous a envoyé le fichier, demandez une nouvelle copie et la durée prévue. Modifier l’en-tête ne permet pas de récupérer la musique perdue.

Les deux modes de conversion vérifient maintenant les fichiers RIFF/WAVE classiques avant l’encodage. Une longueur déclarée supérieure à la taille du fichier, un bloc audio vide ou une trame PCM incomplète bloquent l’export. Un fichier valide peut quand même être trop court si la sélection de départ était incorrecte.
