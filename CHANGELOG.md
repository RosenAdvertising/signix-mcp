# Changelog

## 0.2.0 — 2026-12-16 (unreleased)

- Send SubmitDocument, ConfirmDownload and SubmitAjax writes once, even on HTTP 429, 5xx, busy codes 106 and 107, or a timeout. Reserve automatic retries for known reads.
- Identify sensitive links and flag overwrites, notifications, submissions and retention changes as destructive writes. Keep existing confirmation inputs.
- Reject unapproved URL hosts and unsafe document filenames. Use a standard-library XML parser that refuses document types.
- Omit service payloads, URLs and credentials from tool errors.
- Add display titles, explicit safety hints, three workflow prompts and four discovery and guidance resources.
- Add offline discovery, error and stdio contract checks, registry metadata and client setup examples.

## 0.1.0

- Initial SIGNiX tools with stdio and Streamable HTTP support.
