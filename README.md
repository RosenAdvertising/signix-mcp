<p align="center"><a href="https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=signix-mcp"><img src="https://image.rosenadvertising.com/datalink/readme-banner-v2.png" alt="DataLink by Rosen Advertising. Ask about hosting." width="100%"></a></p>

# SIGNiX MCP server

This Model Context Protocol (MCP) server helps signing teams manage SIGNiX FlexAPI transactions.

Check whether signing is complete for a document set.

MCP tool call (your MCP client sends this; it isn't a standalone Python script)

```python
query_transaction_status(document_set_id="4b8e2d71c9a54f06")
```

Example response

```json
{
  "status": {
    "code": 0,
    "description": "success"
  },
  "response_type": "OperationRs",
  "data": {
    "response": {
      "state": "Complete"
    }
  }
}
```

`status.code: 0` means the API request succeeded. The signing state is in `data.response.state`.

## What it does

- Check the status of a known transaction and retrieve signed PDFs or audit evidence.
- Generate short-lived signer and submitter access links.
- Submit PDFs, correct a signer email, resend a pickup email or pause and resume signing.

## Scope and limits

**12 tools** (6 read-only, 6 write) · **3 prompts** · **4 resources**

FlexAPI access is required. Look up a transaction by document set ID or, where supported, a 36-character client transaction ID. The server limits status checks to one per identifier every ten minutes. Use the same ID for each check. Each tool handles a single transaction, so there is no account-wide search and no result spans multiple pages. The server can't delete transactions directly. It also doesn't support SIGNiX's request for listing the notaries linked to your account.

Submissions accept 1–99 members and 1–99 PDFs. Each inline PDF needs a plain filename and must be at most 10 MiB after decoding. Downloads return the file bytes to the client. Confirming receipt is a separate write that can trigger deletion under the account's retention policy.

Version 0.2.0 targets MCP 2026-07-28 with the Python SDK `mcp>=2.3,<3`. Stdio is the default transport.

## Install

Use Python 3.10 or newer and [uv](https://docs.astral.sh/uv/). Clone the repository and install the locked dependencies.

```sh
git clone https://github.com/RosenAdvertising/signix-mcp.git
cd signix-mcp
uv sync --locked
cp -n .env.example .env && chmod 600 .env
```

Replace the placeholders in `.env` before starting. The server reads the process environment. The launch commands use `uv` to load the file.

Request [FlexAPI Quick Start credentials](https://www.signix.com/development-community-getting-started). Use the assigned environment. Test mode includes the required Demo element and uses the fixed webtest endpoint.

| Variable | Required | Source and purpose |
| --- | --- | --- |
| `SIGNIX_SPONSOR` | Yes | Sponsor assigned by SIGNiX. |
| `SIGNIX_CLIENT` | Yes | Client identifier assigned by SIGNiX. |
| `SIGNIX_USER_ID` | Yes | User assigned for the selected environment. |
| `SIGNIX_PASSWORD` | Yes | Password supplied by SIGNiX. Keep it in a secret store. |
| `SIGNIX_ENVIRONMENT` | Yes | Choose `test` or `production` to match the account. |
| `SIGNIX_TIMEOUT_SECONDS` | No | Per-phase timeout in seconds, default 90. |
| `SIGNIX_MAX_RETRIES` | No | Retries per read from 0 to 8, default 3. |
| `SIGNIX_BACKOFF_SECONDS` | No | Initial wait in seconds, default 0.5. |
| `SIGNIX_ALLOWED_URL_HOSTS` | No | Administrator-approved hostnames separated by commas for HTTPS PDF sources, embedding origins and redirects. Empty disables these URL inputs. |

Until an administrator approves hosts, send each PDF inline as Base64 data rather than by URL. Use standard access links, which open SIGNiX's own signing pages without embedding them in your site or redirecting afterward. A host used for PDF URLs also needs SIGNiX approval. Every approved host must resolve only to public IP addresses.

## Connect a client

Replace both absolute paths with your checkout and private environment file paths. Restart the client after saving the configuration.

### Claude Desktop

Add this entry to `claude_desktop_config.json`.

```json
{
  "mcpServers": {
    "signix": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/signix-mcp",
        "--env-file",
        "/absolute/path/to/signix-mcp/.env",
        "signix-mcp"
      ]
    }
  }
}
```

### Claude Code

```sh
claude mcp add signix -- uv run --locked --directory "/absolute/path/to/signix-mcp" --env-file "/absolute/path/to/signix-mcp/.env" signix-mcp
```

### Cursor

Use this configuration in `~/.cursor/mcp.json`.

```json
{
  "mcpServers": {
    "signix": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/signix-mcp",
        "--env-file",
        "/absolute/path/to/signix-mcp/.env",
        "signix-mcp"
      ]
    }
  }
}
```

### Codex

Add the following to `~/.codex/config.toml`.

```toml
[mcp_servers.signix]
command = "uv"
args = ["run", "--locked", "--directory", "/absolute/path/to/signix-mcp", "--env-file", "/absolute/path/to/signix-mcp/.env", "signix-mcp"]
```

## Verify

Run these tests from the repository root to check MCP discovery for all 12 tools without contacting SIGNiX.

```sh
uv run --locked pytest -q
```

To check your connection, call `query_transaction_status` with the document set ID of a test transaction. The response includes both the request status and the current signing state.

## Tools

<!-- tools:start -->
| Tool | What it does |
| --- | --- |
| `query_transaction_status` | Shows transaction, signer and document progress (`SubmitAjax`). Limited locally to one query per transaction identifier every 10 minutes. |
| `download_completed_documents` | Retrieves the executed PDFs, required legal evidence, and optional field data and certificate of completion (`DownloadDocument`). Does not confirm receipt. |
| `download_transaction_audit` | Retrieves signed PDF or XML evidence without the transaction PDFs (`DownloadDocument`). |
| `download_single_document` | Retrieves one PDF by its `PDF:...` identifier (`SubmitAjax`). |
| `get_signer_access_link` | Creates an individual signer link (`GetAccessLink`). Default links are single-use and expire after 60 seconds. |
| `get_submitter_access_link` | Creates a short-lived link to the submitter Wizard and status interface, with explicit permissions (`GetAccessLink`). |
| `submit_transaction` | Creates and optionally starts a transaction (`SubmitDocument`). Requires `confirm=true`. |
| `update_signer_email` | Corrects one in-process signer email (`SubmitAjax`). Requires `confirm=true`. |
| `resend_signer_pickup_email` | Sends another pickup email (`SubmitAjax`). Requires `confirm=true`. |
| `suspend_transaction` | Temporarily stops signer access (`SubmitAjax`). Requires `confirm=true`. |
| `resume_transaction` | Continues a suspended workflow (`SubmitAjax`). Requires `confirm=true`. |
| `confirm_document_download` | Confirms durable receipt (`ConfirmDownload`). Requires `confirm=true`. This moves a complete transaction to `PendingDeletion` and can permit deletion under the account retention policy. |
<!-- tools:end -->

## Prompts

<!-- prompts:start -->
| Prompt | Inputs | Outcome |
| --- | --- | --- |
| `review_progress` | `document_set_id` | List pending roles. Once signing is complete, compare the audit trail with the reported events. |
| `check_archive` | `document_set_id` | Check expected files against the saved archive. |
| `review_invitation` | `document_set_id` | Check eligibility before an approved pickup email resend. |
<!-- prompts:end -->

## Resources

<!-- resources:start -->
| Resource | Purpose |
| --- | --- |
| `signix://capabilities` | Available tools, operations, prompt inputs and resources in JSON. Each tool's `pagination` field is `null` because no result spans multiple pages. |
| `signix://guide/workflows` | Lookup steps and examples. |
| `signix://reference/workflows` | Roles, transaction IDs and evidence types. |
| `signix://reference/safety` | Account requirements, operation effects, retries and error recovery. |
<!-- resources:end -->

## Safety

The six writes require `confirm=true`. SIGNiX may send email unless the transaction is submitted suspended. Check the recipient before sending a notification. After `download_completed_documents`, save the signed documents and evidence and verify the saved copies. Only then call `confirm_document_download`. This separate receipt can move the set to `PendingDeletion`.

In [webtest](https://www.signix.com/development-community-tips-and-tricks), use only fictional documents, approved test identities and real mailboxes you control. For SelectOneClick or SMSOneClick the documented test values are SSN `910000000` and date of birth `00/00/0000`. Test signatures may initially appear untrusted.

Tool annotations describe what each operation does. The MCP host handles approvals, and SIGNiX controls account permissions. Returned text can include untrusted input.

### HTTP mode

**Anyone who can reach the port can read private records and run write tools with the server's credentials.** There is no built-in client authentication or TLS. Keep the loopback default. For remote use, restrict the network and require an authenticated TLS front end. Host and Origin checks protect against DNS rebinding and do not authenticate clients.

```sh
SIGNIX_MCP_TRANSPORT=streamable-http uv run --locked --env-file .env signix-mcp
```

Point a Streamable HTTP client at `http://127.0.0.1:8080/mcp`. Modern requests are stateless POSTs. Legacy clients may hold an event stream open. Configure proxy timeouts accordingly.

| Variable | Default | Purpose |
| --- | --- | --- |
| `SIGNIX_MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` (case-insensitive). An empty value selects `stdio`. |
| `SIGNIX_MCP_HOST` | `127.0.0.1` | Bind address. An empty value selects `127.0.0.1`. `127.0.0.1`, `localhost` and `::1` use the SDK's built-in Host and Origin checks. Any other value requires `SIGNIX_MCP_ALLOWED_HOSTS`. Matching is exact and case-sensitive. |
| `PORT` | `8080` | Port. Must be an integer. A non-integer or empty value stops the process. |
| `SIGNIX_MCP_ALLOWED_HOSTS` | unset | Comma-separated `Host` header values accepted on a non-loopback bind, such as `mcp.example.com:8080` or `mcp.example.com:*`. |
| `SIGNIX_MCP_ALLOWED_ORIGINS` | unset | Comma-separated `Origin` values accepted on a non-loopback bind, such as `https://client.example.com`. Other origins receive 403. Requests without an `Origin` header are accepted. |

## Security and privacy

The server posts form-encoded XML with account credentials to the selected SIGNiX HTTPS endpoint. Access links are confidential. Default signer links expire after 60 seconds. Keep links, PDF bytes and signer identity data out of tickets and transcripts. Error messages omit raw response bodies and credentials. Avoid HTTP debug tracing. See [SECURITY.md](SECURITY.md) for private reporting.

## Troubleshooting

- **Authentication or permission error.** Check the assigned account, credentials and access to the target record.
- **Missing server.** Verify both absolute paths, the uv executable and the client configuration. Restart the client.
- **Rate or timeout error.** Each submission, change and receipt confirmation is sent once. Verify the outcome before repeating a write. Only status queries, document downloads and access link requests retry on HTTP 429, 5xx or SIGNiX busy codes 106 and 107. The server retries up to three times by default, doubling the delay from 0.5 seconds. Connection failures and timeouts do not retry. Wait ten minutes between status checks.
- **Unexpected JSON token.** Keep startup messages and wrapper output off stdout. Inspect stderr for missing settings.
- **HTTP connection refused.** Check the transport setting, port and `/mcp` path. Check allowed hosts and origins if a request is rejected.

## Development

```sh
uv lock --check
uv run --locked pytest -q
uv run --locked ruff check .
```

The suite tests stdio and Streamable HTTP with mocked SIGNiX responses. It needs no live account. For bug reports, include steps to reproduce the problem using fictional signer data. See the [changelog](CHANGELOG.md).

## License

[MIT](LICENSE)

Built and maintained by [Rosen Advertising](https://rosenadvertising.com/).<br>
Ask about hosting with [DataLink](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-footer&utm_campaign=signix-mcp).
