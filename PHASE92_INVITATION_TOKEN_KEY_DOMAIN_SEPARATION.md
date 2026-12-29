# Phase 92 — Invitation Token Key-Domain Separation

## Problem
Phase 90 used the general tenant-secret HKDF derivation for both tenant database URI encryption and invitation outbox token encryption. AES-GCM associated data prevented cross-record substitution, but sharing a derived key across cryptographic purposes was unnecessary key reuse.

## Implementation
- New invitation tokens use a dedicated HKDF salt and info context, producing an invitation-purpose AES key separate from tenant URI encryption keys.
- New ciphertexts use the versioned prefix aesgcm:invitation:v2:.
- Decryption continues to accept v1 ciphertexts using the original derivation, preserving pending outbox jobs created before this change.
- Tenant URI encryption and its existing ciphertext format are unchanged.

## Validation
- Synthetic tests verify v2 round-trip encryption, the v2 prefix, invitation-ID associated-data binding, and decryption of a legacy v1 ciphertext.
- CI results are pending; no test success is claimed before GitHub Actions completes.

## Key management note
The existing configured master-secret fallback is intentionally unchanged to avoid silently stranding existing encrypted records. Rotation of TENANT_SECRET_ENCRYPTION_KEY requires a separately planned re-encryption/key-version workflow covering both tenant credentials and pending invitation outbox records.

## Operational safety
- No Production or Preview database access, migrations, deployments, secrets, environment variables, or user data changes.
- No paid service or live email is introduced.
- Production MEMORY_ENABLED=false and strict ₹0 recurring spend remain unchanged.
