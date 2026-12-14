# Why can I play an Ogg file but not export one?

[Français](#fr) · [Converter](../convert_flower/sound.py) · [Regression tests](../tests/test_sound.py)

Playing a file requires a decoder. Saving a new copy requires an encoder. A build of FFmpeg may include one without the other.

In Convert Flower, **OGG** requests Vorbis through `libvorbis`. **OPUS** requests Opus through `libopus` and saves a separate `.opus` file. Both use lossy compression. The converter keeps your original and never switches codecs for you.

1. Check which codec the recipient can open. If they specifically need Vorbis, an Opus export with a different filename will not work.
2. Check the available encoders with `ffmpeg -hide_banner -encoders`. Look for the exact name in the audio section. A missing encoder message may list other candidates from that build.
3. If the recipient accepts Opus and your build lists `libopus`, try a short copy with `convert-flower audio convert mix.wav to=opus`. Keep the source WAV for future edits.
4. Listen to the start and end of the new file in the destination player. To verify a codec, run `ffprobe -v error -show_entries stream=codec_name,channels "mix converted.opus"` using the actual output name. A stereo Opus copy should report `opus` and two channels.

If you need help, send the requested format, encoder name and FFmpeg version. Leave recording names and folder paths out of the support message.

<a id="fr"></a>

## Pourquoi puis-je lire un fichier Ogg sans pouvoir en créer un ?

La lecture utilise un décodeur. L’export nécessite un encodeur. Votre version de FFmpeg peut proposer l’un sans l’autre.

Dans Convert Flower, **OGG** demande Vorbis avec `libvorbis`. **OPUS** utilise `libopus` et crée un fichier `.opus` distinct. Les deux formats utilisent une compression avec perte. L’application conserve l’original et vous laisse choisir le format.

1. Vérifiez quel codec le destinataire accepte. Si le destinataire exige Vorbis, renommer un fichier Opus ne suffit pas.
2. Lancez `ffmpeg -hide_banner -encoders` et cherchez le nom exact dans les lignes audio. En cas d’encodeur manquant, le message peut proposer d’autres formats disponibles dans cette version.
3. Si le destinataire accepte Opus et que `libopus` figure dans la liste, essayez un court extrait avec `convert-flower audio convert mix.wav to=opus`. Conservez le WAV original pour garder toute sa précision.
4. Écoutez le début et la fin dans le lecteur de destination. Utilisez la commande `ffprobe` ci-dessus avec le nom du fichier obtenu. Pour un export Opus stéréo, vérifiez que le codec est `opus` et que le fichier contient deux canaux.

Si vous contactez l’assistance, indiquez le format demandé, le nom de l’encodeur et la version de FFmpeg. Omettez les noms des enregistrements et les chemins des dossiers.
