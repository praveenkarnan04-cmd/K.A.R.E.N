from memory import config_manager


def _use_temp_config(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    monkeypatch.setattr(config_manager, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_manager, "CONFIG_FILE", config_dir / "api_keys.json")


def test_owner_voice_greetings_use_exact_defaults_when_unconfigured(tmp_path, monkeypatch):
    _use_temp_config(tmp_path, monkeypatch)

    assert config_manager.get_owner_voice_greetings() == (
        "Welcome home, Boss. KAREN waiting for your command.",
        "Who the hell are you? You're not my boss!",
    )


def test_owner_voice_greetings_load_custom_values_without_replacing_other_config(
    tmp_path, monkeypatch,
):
    _use_temp_config(tmp_path, monkeypatch)
    config_manager.CONFIG_DIR.mkdir(parents=True)
    config_manager.CONFIG_FILE.write_text(
        '{"assistant_name": "KAREN", "unrelated_setting": true}',
        encoding="utf-8",
    )

    config_manager.update_config(
        owner_greeting="Hello, owner.",
        unknown_speaker_greeting="Please identify yourself.",
    )

    assert config_manager.get_owner_voice_greetings() == (
        "Hello, owner.",
        "Please identify yourself.",
    )
    saved = config_manager.load_api_keys()
    assert saved["assistant_name"] == "KAREN"
    assert saved["unrelated_setting"] is True


def test_blank_owner_voice_greetings_fall_back_to_defaults(tmp_path, monkeypatch):
    _use_temp_config(tmp_path, monkeypatch)
    config_manager.update_config(owner_greeting="  ", unknown_speaker_greeting="")

    assert config_manager.get_owner_voice_greetings() == (
        "Welcome home, Boss. KAREN waiting for your command.",
        "Who the hell are you? You're not my boss!",
    )
