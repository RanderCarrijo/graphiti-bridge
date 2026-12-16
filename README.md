# Graphiti Bridge

Connect Obsidian to a local Graphiti knowledge graph. Maintained by **Rander Carrijo**.

**Current release scope:** Search Markdown notes anywhere in the open vault, or opt into authenticated, read-only search of an existing Graphiti server. This release does not ingest files, project notes, install a server, or migrate a vault. If your Graphiti deployment already performs ingestion and projection, it remains responsible for both.

## Search your whole vault

Open **Graphiti Bridge: Open panel**, enter a word or terms under **Search the whole vault**, and select **Search vault**. It searches Markdown paths and text across projects, including notes that Graphiti has not indexed. It ignores case and accents and shows up to 30 matching notes, with their paths. Select a result to open the note. This mode works offline, requires no companion or token, and never sends the query or note text to Graphiti.

To search facts instead, expand **Search Graphiti facts by project**. Only the groups authorized by the companion can be selected.

## What you need for Graphiti fact search

Graphiti Bridge is a **read-only Obsidian interface**, not a Graphiti installer. It works with a compatible Graphiti MCP server and a small Python companion, all on the same computer. The plugin does not install or update either service.

- Obsidian desktop **1.14.4 or later** and Python **3.11 or later**. Mobile is not supported.
- A Graphiti MCP server using session-based Streamable HTTP protocol `2025-11-25` that exposes a group-scoped `search_memory_facts` tool.
- The Graphiti group ID you want to search and, for the first test, a fact that already exists in that group.

### Which credentials go where?

| Credential | Where to configure it | What it does |
| --- | --- | --- |
| AI provider API key, if required | On the **Graphiti server** only | Authenticates Graphiti to its configured model or embedding provider. |
| Bridge token | In the **Python companion** and **Obsidian SecretStorage** | Authorizes the plugin to connect to the companion over loopback. It is not an AI provider key. |

Never paste a provider key into Obsidian. A supported local model and embedding setup may not require a paid provider API key. If your Graphiti is already working, keep its existing configuration.

## Path A: I already have Graphiti

1. Leave the existing server, database and vault integrations running. Find the local Streamable HTTP endpoint, for example `http://127.0.0.1:8000/mcp` or `http://127.0.0.1:8000/mcp/`. Use `127.0.0.1` literally; this version does not accept a remote hostname or a stdio transport.
2. Find the exact Graphiti group ID and pick a non-sensitive fact in it that you can recognize. The group ID is often different from the Obsidian vault name.
3. Go to [Connect Obsidian](#connect-obsidian). You do not need to change providers or start a second Graphiti instance.

## Path B: I am starting from scratch

1. Install Docker with Compose, then open the [official Graphiti MCP setup guide](https://github.com/getzep/graphiti/tree/main/mcp_server#installation). Follow its FalkorDB + MCP option, which runs the database and server together. If you already manage a supported database, use the upstream instructions for that setup instead.
2. Configure the language model and embedder **in Graphiti**. The upstream default uses OpenAI; if using that option, supply `OPENAI_API_KEY` only to the server, using the upstream configuration instructions. For another provider or a local setup, follow [Graphiti's model configuration guide](https://github.com/getzep/graphiti#using-graphiti-with-openai-compatible-providers-and-local-llms). A hosted provider may charge for requests, including query embeddings.
3. Before starting Compose, review the published ports. Bind the host-side MCP port to loopback, for example `127.0.0.1:8000:8000` in the Compose port mapping if using port 8000. Do not publish the database or its dashboard to the network; remove unnecessary mappings or bind them to loopback too. Start Graphiti using the upstream guide and use the actual `/mcp` or `/mcp/` endpoint published by your setup.
4. Using your Graphiti MCP client, store one synthetic fact in a dedicated test group, for example `demo-bridge`: “The test lighthouse is blue.” Wait until the fact is searchable in that client. The plugin cannot add the fact, and a queued write is not the same as a searchable fact.
5. Go to [Connect Obsidian](#connect-obsidian), using that test group. The default server setup does not automatically turn vault notes into facts.

## Connect Obsidian

1. From the **Graphiti Bridge source folder** (the folder containing `bridge/`), generate a token with Python and save it in your password manager. The command displays the token once; don't share it, commit it, save it in a note, or include it in screenshots.

   ```sh
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   Use `python3` instead if that is the command for Python 3 on your computer.
2. Start the companion from the same folder. Replace `demo-bridge` with the exact group ID from your Graphiti, and use its actual endpoint. `test-vault` is an identifier you choose here and enter again in Obsidian. Repeat `--group` only for groups you intend to allow.

   ```sh
   python -m bridge.server --endpoint http://127.0.0.1:8000/mcp/ --port 18180 --vault-id test-vault --group demo-bridge
   ```

   Enter the Bridge token at the hidden prompt and keep the terminal open. The companion listens only on `127.0.0.1`. If port 18180 is already in use, pick a free port and use the same value in both the command and Obsidian.
3. Install the plugin in a **test vault** first. If you have official release assets, use its `main.js`, `manifest.json`, and `styles.css`. To build the plugin yourself, use Node.js 22 in the Bridge source folder:

   ```sh
   npm ci --ignore-scripts
   npm run build
   ```

   Copy the three files into `.obsidian/plugins/graphiti-bridge/` inside the test vault, next to one another. Reload the vault if Obsidian does not list the new plugin, and enable **Graphiti Bridge** under Community plugins. No Community Directory approval is needed for a manual local install.
4. In **Settings → Graphiti Bridge**, set **Local bridge port** to `18180` (or the port you chose) and **Vault identifier** to `test-vault` (or your identifier). Under **Bridge token**, create or select an Obsidian secret containing the same Bridge token. Select **Test** and check that search is available.
5. Open the command palette, run **Graphiti Bridge: Open panel**, expand **Search Graphiti facts by project**, and select **Connect / refresh**. Confirm **Connected · read-only**. Select your group and search for the fact you seeded or already know. Seeing the expected fact with its status is the success check, not just seeing the panel open.

### If something does not work

- **Connection failed:** check that the companion is running and that the port, vault identifier and Bridge token agree. Do not replace the Bridge token with a provider key.
- **Connected · upstream unavailable:** the companion answered, but the Graphiti MCP server did not offer compatible search. Check the upstream endpoint and protocol; HTTP success on its own is not a compatibility check.
- **Zero matching facts:** confirm the exact group and search for a known fact. If a write was just queued, wait for it to become searchable. Historical and scheduled facts are hidden by default. The companion checks up to 100 candidates for active facts and the panel indicates when that limit may have hidden more matches. Update both the plugin and the Python companion to use this behavior.
- **Stop the manual session:** press Ctrl+C in the companion's terminal. Your Graphiti server, database and vault stay in place.

### If you use an agent workflow such as `$rd`

Keep it configured as before. The plugin does not edit your notes, register decisions or replace an agent's project context or MCP connection. Vault search only reads Obsidian notes locally. Fact search uses a separate, read-only companion. Do not stop your existing ingestion or projection services to install it.

## Existing Graphiti workflow

If your local Graphiti MCP service already handles raw ingestion and note projection,
pass `--workflow-vault` with the local vault directory when you start the bridge. The
panel will then show database availability, projection configuration and watcher
state when the service exposes a matching `/health` response. The status describes
the service, not completion of an individual document or a synchronization run.
The bridge requests only status and search. The existing service remains responsible
for scheduling, ingesting and writing notes. The bridge does not start or replace it.

## Network and privacy disclosures

The plugin connects only to the configured port on 127.0.0.1. It sends the bridge token, vault identifier, selected group and search query. The local companion service forwards search requests to a separately configured loopback Graphiti MCP endpoint. Graphiti may contact a configured external inference or embedding service depending on the user's server configuration. Review that service's data handling before connecting. The plugin does not contain provider credentials, telemetry, analytics, external assets, automatic installation or automatic updates. It does not read files outside the vault. Vault search reads only Markdown notes in the current vault through the Obsidian API, and never sends them or its query over the network. Neither search mode writes notes.

Graphiti's reference MCP implementation does not enforce authentication or authorization; restrict access to trusted local processes. The bridge token and group allowlist protect its own endpoints, but do not protect an independently accessible upstream port. Multi-user deployments and remote access are not supported. See SECURITY.md.

## Migration preflight

Run `python -m bridge.audit /path/to/test-vault` to inspect the legacy folder layout without writing any files. It reports only counts of managed and unmanaged notes, ambiguous blocks, source formats, unavailable files and legacy ingestion state presence. It does not validate completed graph operations or authorize a migration. Use a vault copy for all development and compare the results against the original integration before enabling a writer.

## Tests

Run `npm test` for the service and vault search tests and `npm run build` for type checking and compilation. Pull requests and pushes to main run both commands on Linux with Node.js 22 and Python 3.11. Unit tests use isolated fixtures; they are not end-to-end validation of Graphiti, Obsidian or database persistence.

## License

MIT. See LICENSE. Graphiti and Obsidian are separate projects with their own licenses and terms.

### Verify a release

Download the release assets and verify their GitHub build attestations:

```sh
gh attestation verify main.js --repo RanderCarrijo/graphiti-bridge
gh attestation verify styles.css --repo RanderCarrijo/graphiti-bridge
gh attestation verify manifest.json --repo RanderCarrijo/graphiti-bridge
```

Attestations are available starting with version 2.0.1.
