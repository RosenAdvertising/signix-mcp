# Security policy

## Reporting a problem

Use the repository's private security advisory channel when enabled. Otherwise contact the maintainers privately through [Rosen Advertising](https://rosenadvertising.com/) to arrange a secure exchange. Keep sensitive details out of public issues. Include the affected version, transport, expected behavior and a minimal synthetic reproduction. Remove credentials, record identifiers, request and response bodies, and signed links.

## Running the server

Use the latest reviewed version with a least-privileged account. Limit local environment file permissions to the operator. Rotate exposed credentials with SIGNiX, restart the server and review activity for unexpected changes.

The server posts form-encoded XML with account credentials to the selected SIGNiX HTTPS endpoint. Treat access links as secrets. Default signer links expire after 60 seconds. Keep links, PDF bytes and signer identity data out of tickets and transcripts.

The six writes require `confirm=true`. Submissions may send email unless suspended. Check the recipient before any notification. `download_completed_documents` requests an explicit receipt step. Only use `confirm_document_download` after verifying durable storage of signed documents and evidence. This write can move the set into PendingDeletion.

In [webtest](https://www.signix.com/development-community-tips-and-tricks), use only synthetic documents and approved test identity data. Use real mailboxes you control. For SelectOneClick or SMSOneClick the documented test values are SSN `910000000` and date of birth `00/00/0000`. Test signatures may initially appear untrusted.

Prefer stdio. HTTP mode has no authentication or TLS and grants reachable clients access to writes. Keep the listener private behind authenticated TLS if remote access is necessary. Restrict accepted Host and Origin values. Disable verbose request logs and secure any retained output.
