# Security policy

## Reporting a problem

Please do not open a public issue for a security problem. Use **Security → Report a vulnerability** on the repository page (GitHub private vulnerability reporting). Say what you ran, what happened and what you expected.

Fixes go into the latest release.

## What counts

groundlint reads documents and web pages it does not trust. These would be security bugs:

- A checked document, source file, web page or model reply that runs script in the HTML report or injects control sequences into the terminal.
- A link that makes groundlint request a private or local network address without `--allow-private-urls`.
- An API key that is logged, written into a report, or sent to a server the user did not choose.
- A report written over an input file.

## What is expected behaviour

- URLs cited in the checked text are requested. Use `--no-web` to prevent this.
- With a cloud provider selected, claims and source passages are sent to it.
- A model can be misled by text written to manipulate it, and return a wrong verdict. Check the evidence shown with each one.
