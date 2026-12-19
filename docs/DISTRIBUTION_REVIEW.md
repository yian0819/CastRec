# Distribution review

CastRec is an unofficial personal project. The [platform brand guidelines](https://about.moi.st/en/guideline/) restrict use of the platform name in product names; CastRec uses it only to describe the supported service.

The [developer page](https://twitcasting.tv/indexapi.php?hl=ja) describes application registration and end-user OAuth authorization. The [API reference](https://apiv2-doc.twitcasting.tv/) documents the implicit flow with a public client_id in the authorization URL and requires keeping ClientSecret confidential. The application includes only the public ID. Tokens remain protected per user. Respect [service terms](https://ja.twitcasting.tv/indexlicense.php), API limits and creators' rights. No real authorization was performed during publication preparation.

The source uses MIT for original code. The Windows build does not bundle FFmpeg or FFprobe. Users supply them separately. Qt/PySide6 dynamic libraries remain separate in the onedir layout; the unused Virtual Keyboard plugin and library are excluded. See THIRD_PARTY_NOTICES.md for component terms. Before uploading binaries, verify the actual frozen payload, applicable corresponding sources, notices and library replacement rights. Build output is not automatically cleared by this document.

The release build excludes Qt Virtual Keyboard and unused PDF/QML/Quick/OpenGL libraries. Qt Core, Gui, Network, Svg and Widgets remain dynamically replaceable. The release source archive contains matching Qt base/Svg and PySide source, pycountry, certifi and PyInstaller sources. Native OpenSSL, libxml2 and libxslt license texts are included. The build extracts upstream Qt license and attribution texts and verifies source hashes. FFmpeg is an external prerequisite.
