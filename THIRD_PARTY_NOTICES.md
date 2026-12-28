# Third-party notices

## Windows installer

Jarvis Desktop's MIT license covers its original work. The packaged components retain their own licenses.

* [CPython 3.14.11](https://www.python.org/downloads/release/python-31411/) is the official Windows x64 embedded distribution. The installer configures the module search path in python314._pth. Its license and component notices are in runtime/LICENSE.txt.
* The Python packages are listed with hashes in [windows.lock](packaging/windows.lock). Each installed distribution contains license files under its own .dist-info directory in runtime/packages. These include the licenses for Pillow's bundled libraries and aiohttp's llhttp.
* Setup was built with [Inno Setup](https://jrsoftware.org/isinfo.php), copyright © 1997–2026 Jordan Russell. Portions copyright © 2000–2026 Martijn Laan.

No AI or speech recognition model weights are distributed in this installer. External models and services have separate terms.

## Opensky

The Windows pointer lending and restoration logic in DesktopBridge.cs adapts code from Opensky. Its original MIT notice follows.

Il percorso Windows per l'uso temporaneo del puntatore in `DesktopBridge.cs` adatta il meccanismo di prestito e restituzione di [app/pointer.js](https://github.com/saadkamal/opensky/blob/f381708903082ff802ca7e0c8e83c18388d73153/app/pointer.js). Jarvis dà precedenza al mouse fisico, senza bloccarlo. Su un controllo accessibile usa Windows UI Automation direttamente.

Il testo di licenza seguente si applica al contributo Opensky.

MIT License

Copyright (c) 2026 Saad Kamal and Opensky contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
