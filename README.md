# Jarvis Desktop

**Control Windows apps with text or voice.** Jarvis can fill empty fields and press buttons through Windows accessibility. You choose the model, approve actions and decide when to share a screen.

**[Download for Windows x64](https://github.com/francescogruner/jarvis-desktop/releases/latest/download/Jarvis-Desktop-Setup-x64.exe)** · [Watch the 19-second recording](https://github.com/francescogruner/jarvis-desktop/releases/download/v0.1.1/Jarvis-Desktop-demo.mp4) · [Release notes and checksums](https://github.com/francescogruner/jarvis-desktop/releases/latest) · [Italiano](README.it.md)

Experimental · MIT · English and Italian interface · Windows 10 (1809+) / 11 x64

<a href="https://github.com/francescogruner/jarvis-desktop/releases/download/v0.1.1/Jarvis-Desktop-demo.mp4"><img src="docs/browser-demo.gif" width="864" alt="Two live Chrome windows swap places. Jarvis searches for Alps, selects an illustration, enters a headline and opens the story preview."></a>

**Two Chrome windows, five actions.** The recording runs at normal speed on two local demo pages. A script arranges the windows and calls the Jarvis Windows bridge in a fixed order. The bridge enters the search term, clicks Search, picks a cover, fills the headline and opens the preview. The pages share the selected cover. No AI planner was used for this recording.

In a [separate two-monitor test](docs/two-monitors.png) with WinForms controls, the original window retained keyboard focus in all 106 samples. Both overwrite attempts were rejected. Other apps can take focus.

**Looking for the original voice project?** [Jarvis Voice Assistant (2025)](https://github.com/francescogruner/Jarvis-Voice-Assistant) has the Gemini and Ollama versions with Faster-Whisper and VibeVoice. Desktop is the Windows automation project.

## Try it without an AI account

1. Download **Jarvis-Desktop-Setup-x64.exe** and install it for your Windows account. Open **Jarvis Desktop** from Start. Your browser opens a local tab.
2. Select **Check this PC**. Jarvis reads available Windows information including CPU, storage, memory, Defender and update status. This read-only check works without a model, API key, microphone or screen sharing.
3. For AI tasks, run a model in [Ollama](https://ollama.com/download/windows) on this PC and choose **Refresh models** → **Local** → **Start session**. See [model options](#connect-a-model) for LM Studio and OpenAI.

The installer includes an isolated Python runtime and the native Windows bridge. It does not install a system-wide Python, model weights, an account or a background service. This release is **unsigned**. Windows may show a publisher warning. Compare the file hash against [SHA256SUMS.txt](https://github.com/francescogruner/jarvis-desktop/releases/latest/download/SHA256SUMS.txt) before opening it.

~~~powershell
Get-FileHash .\Jarvis-Desktop-Setup-x64.exe -Algorithm SHA256
~~~

<img src="docs/setup-en.png" width="490" alt="First run in English with an optional local model, advanced controls and a PC check that works before model setup">

## A first task

| Try | What to expect |
| --- | --- |
| `Run a system check` | A built-in read-only report, also available before starting a session. |
| `Apri la Calcolatrice` | Ask the planner to open Calculator. Review the proposed step. |
| `Quali pulsanti ci sono nella Calcolatrice?` | Ask which buttons Calculator exposes to Windows accessibility tools. |

The setup, main controls and PC check are available in English and Italian. The planner, voice commands, action details and some error messages are Italian-first. The examples above work best with an Italian-speaking model. Review the target and text before approving any action.

**Cancel task** stops work on the current request. **Stop** also ends screen and microphone capture. Press **Esc** in the Jarvis tab, or use the emergency shortcut shown during your session from another application. End the session by closing the tab. Reopen Jarvis from Start for a fresh connection. Uninstall from Windows **Installed apps**.

## Connect a model

| Option | Setup |
| --- | --- |
| Ollama | Start the local server with a downloaded model. The default base URL is `http://127.0.0.1:11434/v1`. Select an installed model that follows JSON instructions. |
| LM Studio | Start its local server. Set `JARVIS_LOCAL_BASE_URL` to `http://127.0.0.1:1234/v1` in your user environment and restart Jarvis. |
| Other local model | Use a compatible loopback Chat Completions server. `JARVIS_LOCAL_MODEL` selects a model. `JARVIS_LOCAL_API_KEY` is optional. Verify how your server processes requests. |
| OpenAI | Optional and billed separately. Set `JARVIS_OPENAI_API_KEY` in the process environment. Enable OpenAI and consent to paid requests. Sharing screen frames requires separate permission. |

For local screen understanding select a model that supports images and share only the window or screen you need. Microphone, physical pointer, quick clicks and early movements are optional. The **Mouse, keyboard and voice** section explains what they can do before you turn them on.

### Data and control boundaries

- Jarvis serves a single authenticated browser session on loopback. Reloading the tab invalidates the connection. Preserve the session URL as a secret.
- The configured model can receive requests, application names and authorized window contents. Local mode has no automatic switch to OpenAI. Websites opened during a task can contact their own servers.
- Accessible controls use Windows UI Automation. Physical gestures may move the pointer. A completed click or partial text can remain after an interruption. Start in an empty test window and avoid sensitive workflows.
- Optional offline Italian voice (Vosk), Windows OCR and experimental native duplex engines require the separate [source setup](README.it.md#installazione). The installer ships the basic client. Cloud voice requires compatible API access.

## Build and contribute

Use Windows x64, Python 3.12 x64, a recent browser and the .NET Framework 4.x C# compiler. From the project folder run the following in PowerShell.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\build.ps1
.\.venv\Scripts\python.exe jarvis.py
~~~

- [Testing and reporting issues](CONTRIBUTING.md) · [Build the installer](packaging/README.md)
- [Offline Italian speech setup](README.it.md#parlare-in-locale) · [Screen and input behavior](README.it.md#mouse-e-tastiera-sul-desktop)
- [Optional C engine](inference/README.md) · [AMD inference experiments](inference/AMD.md)

Original work © 2026 Francesco Gruner. Licensed under [MIT](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for bundled libraries and attribution. Model weights and hosted services have their own terms.
