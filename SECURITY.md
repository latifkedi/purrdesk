# Security Policy

Purrdesk runs terminals, stores a local password vault and talks to local AI agents, so security reports matter. Thank you for taking the time.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Use GitHub's private vulnerability reporting instead: go to the [Security tab](https://github.com/latifkedi/purrdesk/security) of this repository and choose **Report a vulnerability**. (Direct link: <https://github.com/latifkedi/purrdesk/security/advisories/new>.)

Please include:

- what you found and why it matters,
- steps to reproduce, or a proof of concept,
- the Purrdesk version (see `VERSION`) and your Windows version.

This is a small independent project. We will try to acknowledge a report within a few days and keep you updated while we investigate. Please give us reasonable time to fix the problem before you disclose it publicly. We are happy to credit you in the fix unless you prefer to stay anonymous.

## Supported versions

Purrdesk is in early preview. Only the latest commit on `main` (currently 0.4.x) receives fixes.

## Scope

In scope: the daemon, the Tauri shell, the UI, the password vault, the sensitivity gate and the installer scripts in this repository.

Examples of things we care about: the daemon reachable from outside `127.0.0.1`, token leaks, an agent reading a private folder or a stored password, prompt injection through shared web pages, secrets or terminal content ending up in logs.

Out of scope: vulnerabilities in the agent CLIs themselves (report those to their vendors), and attacks that already require full control of your Windows account.

## Güvenlik bildirimi (TR)

Güvenlik açığını herkese açık issue olarak açma. Bu deponun Security sekmesinden **Report a vulnerability** ile özel olarak bildir. Sürümü, adımları ve etkiyi yaz. Makul bir düzeltme süresi tanımanı rica ederiz.
