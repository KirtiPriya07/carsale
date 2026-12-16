from app.core.config import Settings


def test_origins_ignore_trailing_slash_and_spaces() -> None:
    settings = Settings(frontend_origins="https://a.example/, http://localhost:3000 ,")
    assert settings.cors_origins == ["https://a.example", "http://localhost:3000"]
