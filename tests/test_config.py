from medika import config


def test_provider_configuration_uses_relative_fallback_or_explicit_private_path(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    for name in ("MEDIKA_SIMPUL_ENV", "MEDIKA_MODEL_URL", "MEDIKA_MODEL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    fallback = tmp_path / ".env.provider"
    fallback.write_text("MODEL_URL=https://example.invalid/v1\nMODEL_API_KEY=test-fallback-key\n")

    settings = config.Settings.load()
    assert settings.source_env == fallback
    assert settings.base_url == "https://example.invalid/v1"
    assert settings.api_key == "test-fallback-key"
    assert settings.validate_provider()

    explicit = tmp_path / "private-provider.env"
    explicit.write_text("MODEL_URL=https://provider.example.invalid/v1\nMODEL_API_KEY=test-explicit-key\n")
    monkeypatch.setenv("MEDIKA_SIMPUL_ENV", str(explicit))
    settings = config.Settings.load()
    assert settings.source_env == explicit
    assert settings.base_url == "https://provider.example.invalid/v1"
    assert settings.api_key == "test-explicit-key"
