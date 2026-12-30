# Security

## Protected

- Production startup requires `SECRET_KEY` to be set to at least 32 characters. Generate one with:
  `python -c "import secrets; print(secrets.token_urlsafe(48))`
- Passwords are bcrypt-hashed. Registration rejects passwords shorter than eight characters, the common-password list, the account email as a password, and inputs over bcrypt's 72-byte limit.
- Access JWTs expire after 30 minutes. Refresh tokens last seven days, are stored as hashes, rotate on refresh, and revoke their family if a revoked token is reused. Logout revokes the refresh token and the current access-token JTI.
- Authentication failures, registrations, matchmaking/LLM work, uploads, and chat sends have bounded rate limits. `X-Forwarded-For` is ignored unless `TRUSTED_PROXY=true`.
- CORS uses the comma-separated `ALLOWED_ORIGINS` setting. Responses include a CSP, request ID, and standard browser security headers. Unexpected request exceptions are logged server-side and return a generic 500 response.
- Uploaded files use server-generated names, an extension allowlist, signature/content checks, and size limits. Downloads require authentication and a match participant relationship.
- WebSocket signaling checks the access token identity, token revocation, accepted match membership, recipient, and block state. API responses omit other users' precise coordinates and private account fields.
- LLM inputs are length-limited, control-character-cleaned, and delimited as untrusted data. Structured results are checked and bounded before storage or display.

## Known limitations

- The rate limiter is process-local and is appropriate only for a single application instance. Multi-instance deployments need a shared limiter such as Redis.
- Email ownership is not verified. Password reset and account-recovery flows are not provided.
- The frontend still uses inline JavaScript and inline styles. The CSP therefore retains `'unsafe-inline'` for scripts/styles; moving scripts and handlers to external files is needed before removing that allowance.
- WebRTC media is peer-to-peer and depends on the configured STUN/TURN infrastructure. Signaling authorization does not encrypt or inspect media beyond WebRTC's transport security.
- Keep backups, SQLite files, Chroma data, upload directories, `.env`, and generated secrets access-controlled. Never expose the test-mode signing-key fallback in a production deployment.

## Configuration and deployment

Copy `.env.example` to `.env`, generate a unique key with the command above, and set `ALLOWED_ORIGINS` to the exact browser origins used by the deployment. Set `TRUSTED_PROXY=true` only when a controlled reverse proxy overwrites forwarded-address headers. Do not use wildcard origins or commit `.env` or generated keys.

Tests set `SKILLSWAP_TEST_MODE=1` and use temporary database/vector paths. The test-only signing-key fallback is not used in non-test environments.
