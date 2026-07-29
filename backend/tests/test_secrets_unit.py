from studio.core.secrets import SecretResolver, default_providers, resolve_secret_value


def test_literal_values_pass_through_unchanged():
    resolver = SecretResolver()
    assert resolver.resolve("sk-plain-token") == "sk-plain-token"
    assert resolver.resolve("  trimmed  ") == "trimmed"
    assert resolver.resolve(None) is None
    assert resolver.resolve("") is None


def test_env_reference_resolves(monkeypatch):
    monkeypatch.setenv("STUDIO_UNIT_SECRET", "resolved-from-env")
    assert resolve_secret_value("env://STUDIO_UNIT_SECRET") == "resolved-from-env"
    # Missing env var fails closed (registered provider returns None).
    monkeypatch.delenv("STUDIO_UNIT_SECRET", raising=False)
    assert resolve_secret_value("env://STUDIO_UNIT_SECRET") is None


def test_file_reference_resolves_absolute_mounted_secret(tmp_path):
    secret_file = tmp_path / "hf_token"
    secret_file.write_text("hf-file-secret\n", encoding="utf-8")
    # file://<absolute-path>: POSIX yields file:///abs/..., Windows file://C:/...; both
    # resolve because the provider only requires an absolute path to an existing file.
    reference = f"file://{secret_file.as_posix()}"
    assert resolve_secret_value(reference) == "hf-file-secret"


def test_file_reference_missing_or_relative_fails_closed(tmp_path):
    assert resolve_secret_value("file:///no/such/secret/file") is None
    assert resolve_secret_value("file://relative/path") is None


def test_unrecognized_scheme_is_treated_as_literal():
    # A secret that happens to contain "://" and no registered provider is preserved.
    resolver = SecretResolver()
    assert resolver.resolve("weird://value-that-is-actually-literal") == (
        "weird://value-that-is-actually-literal"
    )


def test_registered_provider_resolves_and_fails_closed():
    calls = {}

    def vault_provider(reference: str) -> str | None:
        calls["ref"] = reference
        return "vault-secret" if reference == "secret/data/studio#hf" else None

    resolver = SecretResolver()
    resolver.register("vault", vault_provider)
    assert resolver.resolve("vault://secret/data/studio#hf") == "vault-secret"
    assert calls["ref"] == "secret/data/studio#hf"
    # Registered provider that returns None fails closed (does not leak the reference).
    assert resolver.resolve("vault://missing/path") is None


def test_registered_provider_exception_fails_closed():
    def broken(reference: str) -> str | None:
        raise RuntimeError("provider down")

    resolver = SecretResolver()
    resolver.register("vault", broken)
    assert resolver.resolve("vault://anything") is None


def test_default_providers_exposes_env_and_file():
    assert set(default_providers()) == {"env", "file"}
