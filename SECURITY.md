# Security boundaries

Treat the TOML file as trusted operator input. It selects which environment variables
are sent to which servers. Use dedicated credentials, inspect all endpoints, keep
the client token independent of provider keys, and restart after rotating a secret.
The router ignores proxy environment variables for upstream calls.

The service is intended for trusted local clients. Keep it on loopback. Every client
with the shared token has the same permissions. A fallback may disclose the entire
request to a different provider. Configure only approved destinations and leave
fallback off if the prompt must stay with one provider.

Never include raw prompts, provider replies, credentials or private URLs in issues.
Use GitHub's private vulnerability reporting option if available. Otherwise open an
issue asking for a private contact channel without disclosing the vulnerability.
