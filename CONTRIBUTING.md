# Contributing to Jarvis Desktop

Start with a small Windows task you can repeat in a blank app. For example, describe which control gained focus, what you expected and how to reproduce the result with invented text. English and Italian reports are welcome.

## Protect your data

Use synthetic examples. Never post raw desktop recordings, session URLs, credentials, personal file paths, real customer data or unedited logs. For sensitive reports use GitHub's private security reporting option if available. Otherwise ask the maintainer for a private channel without including details publicly.

## Local checks

After the [source setup](README.md#build-and-contribute), use Node.js 22 or later for the JavaScript checks.

~~~powershell
.\.venv\Scripts\python.exe -B -m unittest discover
node --test test_voce_portatile.cjs
node test_live.cjs
node test_motore_c.cjs
~~~

Some checks require optional environments and will be reported as skipped. State the operating system, model, tests you ran and anything you could not verify. A successful scripted task does not establish accuracy on unrelated applications.

For a real accessibility test on Windows, build the test form and run the restricted lab task below. This opens a temporary window. Its planner is scripted and the bridge is restricted to that process.

~~~powershell
.\build.ps1 -Laboratorio
.\.venv\Scripts\python.exe -B -c "import asyncio, test_agente_pc as t; asyncio.run(t.laboratorio())"
~~~

For code changes, preserve explicit consent, loopback-only sessions, the emergency stop and target verification. Include a regression test. Keep generated binaries and local configuration out of Git. By submitting original code you agree to license it under the project's MIT license. Include attribution for third-party work.
