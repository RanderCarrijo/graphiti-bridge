# Security policy

Graphiti Bridge is maintained by Rander Carrijo. Test new installations in a disposable vault before relying on them.

## Report a vulnerability privately

Use **Report a vulnerability** on the [repository's Security page](https://github.com/RanderCarrijo/graphiti-bridge/security). Do not file a public issue with security details, credentials, private vault data, or access tokens.

## Deployment boundaries

The companion listens on IPv4 loopback only, accepts a dedicated bearer token, and enforces its configured group allowlist. The plugin stores a secret reference in its settings, not the token or an AI provider key. Vault search reads Markdown through the current vault API only; it sends neither queries nor notes to the companion. The bridge does not expose write operations. It is not a sandbox and is not designed for remote, shared, or multi-user deployments.

The bridge token does not secure the upstream Graphiti MCP endpoint. Keep the upstream server and its database away from untrusted networks. Review any external model or embedding provider configured in Graphiti before sending private text. Start with a synthetic test.
