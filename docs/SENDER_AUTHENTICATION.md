# Sender Authentication

## Security model

Cosigner does not trust sender authentication claims supplied by callers,
email content, or extraction output.

The `.eml` ingestion pipeline independently verifies DKIM signatures
against owner-pinned public keys. It does not perform DNS lookups.

Authentication levels:

- E0: Unauthenticated. Default when verification fails or configuration
  is unavailable.
- E1: Authenticated by a valid DKIM signature verified with an
  owner-pinned public key.
- E2: Reserved for a future independently attested communication channel.
  `.eml` ingestion cannot assign E2.

Authentication failure is fail-closed. An E0 message must not authorize
automatic payment.

## Owner-pinned key configuration

Set `COSIGNER_DKIM_KEYS_FILE` to a JSON configuration file controlled
by the Cosigner operator.

Example configuration:

    {
      "example-utilities.com": {
        "cosigner-test": "keys/example-utilities-public.pem"
      }
    }

Relative public-key paths are resolved relative to the configuration
file's directory. Absolute paths are also supported.

Example PowerShell configuration:

    $env:COSIGNER_DKIM_KEYS_FILE = "C:\Cosigner\config\dkim-keys.json"

The private signing key must never be placed in the Cosigner
configuration, repository, or runtime environment.

## Verification requirements

The verifier:

- Reads the original `.eml` bytes for signature verification.
- Requires exactly one From, Subject, and DKIM-Signature header.
- Requires exactly one valid sender mailbox.
- Requires the sender domain to match the DKIM signing domain.
- Requires the configured selector and exact signing domain to match
  the owner-pinned configuration.
- Accepts RSA-SHA256 signatures only.
- Requires an RSA public key of at least 2048 bits.
- Rejects signatures using the partial-body `l=` tag.
- Requires From and Subject to be covered by the signature.
- Uses only the configured public key. It does not query DNS.
- Records a SHA-256 digest of the original message and the verification
  outcome as authentication evidence.

A missing configuration, unknown domain or selector, malformed key,
invalid signature, or failed identity check results in E0.

## Key management

Operators are responsible for:

- Obtaining public keys through a trusted out-of-band process.
- Confirming the domain and selector with the sender.
- Protecting the configuration and public-key files from unauthorized
  modification.
- Updating pinned keys through a controlled change process.
- Removing compromised or retired keys promptly.

A key discovered through an email, attachment, or unauthenticated DNS
response must not be trusted merely because it is available.

## Limitations

- E1 proves that the message verifies under the configured key and
  signing domain. It does not prove that the sender's business request
  is legitimate.
- DKIM does not establish that invoice details or payment instructions
  are correct.
- E2 channel attestation is not implemented by `.eml` ingestion.
- Authentication does not bypass policy validation, trusted-payee
  matching, owner approval, or the persistent kill switch.
- This implementation does not send real payments.

## Testing

Run the focused verification tests:

    python -m pytest tests/test_pinned_dkim.py tests/test_pipeline.py -q

Run the complete suite:

    python -m pytest -q
