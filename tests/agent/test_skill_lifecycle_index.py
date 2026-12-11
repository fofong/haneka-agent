"""Frontmatter ``status:`` lifecycle labels surface in the skills index (PLAN-COGNITIVE-OPT-V1
P0-1 M3): a skill the author marks deprecated/experimental/archived must not be offered to the
model as if it were proven current. Unknown or absent values stay unannotated (forward-compatible)."""


def _build_index(tmp_path, monkeypatch, status_line):
    from agent import prompt_builder as pb

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(pb, "get_disabled_skill_names", lambda *_: set())
    skills = tmp_path / "skills"
    skill = skills / "old-guide" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(
        f"---\nname: old-guide\ndescription: Old instructions.\n{status_line}---\nBody.\n",
        encoding="utf-8",
    )
    pb.clear_skills_system_prompt_cache(clear_snapshot=True)
    try:
        return pb._build_skills_system_prompt_inner(skills, [], None, None, None)
    finally:
        pb.clear_skills_system_prompt_cache(clear_snapshot=True)


def test_deprecated_status_annotates_the_index_row(tmp_path, monkeypatch):
    out = _build_index(tmp_path, monkeypatch, "status: deprecated\n")
    assert "[deprecated] Old instructions." in out


def test_experimental_and_archived_annotate(tmp_path, monkeypatch):
    assert "[experimental] Old instructions." in _build_index(tmp_path, monkeypatch, "status: experimental\n")
    assert "[archived] Old instructions." in _build_index(tmp_path, monkeypatch, "status: archived\n")


def test_active_status_is_the_unannotated_default(tmp_path, monkeypatch):
    out = _build_index(tmp_path, monkeypatch, "status: active\n")
    assert "old-guide: Old instructions." in out
    assert "[active]" not in out


def test_unknown_status_is_forward_compatible_without_annotation(tmp_path, monkeypatch):
    out = _build_index(tmp_path, monkeypatch, "status: beta\n")
    assert "old-guide: Old instructions." in out


def test_absent_status_is_unannotated(tmp_path, monkeypatch):
    out = _build_index(tmp_path, monkeypatch, "")
    assert "old-guide: Old instructions." in out
    assert "[deprecated] Old" not in out
