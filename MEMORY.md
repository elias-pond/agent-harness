# Repository memory

- The Windows local API listens on port 8765. Its state lives under .agent-harness by default.
- Session event IDs identify append records. Named branch heads are rebuilt from the JSONL log.
- Keep credentials, customer data, and private transcripts out of this file.
