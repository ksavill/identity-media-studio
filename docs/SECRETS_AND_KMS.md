# Secret vault and KMS integration

Identity Media Studio resolves sensitive credentials (Hugging Face and OpenAI tokens, and
any operator-registered secret) through a pluggable resolver, so secret material can live
in a vault, a KMS-decrypted file, or a mounted secret instead of plaintext in the database
or environment.

## Secret references

Any configured secret value — from the environment (`STUDIO_HF_TOKEN`, `OPENAI_API_KEY`,
…) or a database Setting — may be a literal or a reference resolved at read time:

| Form | Resolves to |
| --- | --- |
| `env://NAME` | the value of environment variable `NAME` |
| `file:///abs/path` | the contents of a mounted secret file (trimmed) |
| `<literal>` | the value unchanged (backward compatible) |

`file://` covers the most common self-hosted pattern: Docker or Kubernetes secret mounts,
or a file written by a Vault Agent / cloud KMS sidecar that decrypts the credential into a
tmpfs path. Only an absolute path to an existing file (≤ 1 MiB) resolves.

Example (Kubernetes secret mounted at `/run/secrets/`):

```text
STUDIO_HF_TOKEN=file:///run/secrets/hf_token
OPENAI_API_KEY=file:///run/secrets/openai_api_key
```

Only recognized schemes are resolved. An unrecognized `scheme://` prefix is treated as a
literal, so a real secret that contains `://` is never mangled. A reference to a
**registered** provider that fails to resolve returns nothing (fail closed) rather than
leaking the reference string as if it were the secret.

## Registering a Vault or cloud provider

Direct HashiCorp Vault or cloud Secrets Manager / KMS integration is added by registering
a `SecretProvider` for a scheme on the process-default resolver at startup:

```python
from studio.core.secrets import default_resolver

def vault_provider(reference: str) -> str | None:
    # reference is everything after "vault://", e.g. "secret/data/studio#hf_token"
    path, _, key = reference.partition("#")
    return read_from_vault(path, key)  # your client; return None on miss

default_resolver().register("vault", vault_provider)
```

Then configure `STUDIO_HF_TOKEN=vault://secret/data/studio#hf_token`. Keep provider calls
fast and side-effect free; the resolver is invoked at startup and whenever secrets are
refreshed.

## Object storage managed keys

Protected object storage uses the storage backend's managed encryption independently of
this resolver. For S3-compatible backends set:

```text
STUDIO_S3_SERVER_SIDE_ENCRYPTION=aws:kms
STUDIO_S3_KMS_KEY_ID=<key-arn-or-id>
```

The application refuses to start with `aws:kms` unless a key id is set. Combine
KMS-encrypted object storage with `file://` or a registered vault provider for credentials
to keep all secret material and protected media under managed keys.
