# Security Policy

## Supported version

Security fixes are applied to the latest version on the `main` branch.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting feature for this repository. Do not include real cleanup manifests, personal paths, filenames, or other private data in a public issue.

## Trust boundary

The application is intentionally local-only and binds to `127.0.0.1`. Keep it that way unless you also add authentication, request validation, and a new threat model. Do not expose port `8768` to a network.

The cleanup API can move files inside the configured root. Review configuration changes carefully and keep `config.local.json` out of version control.
