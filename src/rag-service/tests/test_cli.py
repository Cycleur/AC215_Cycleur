"""The command line (cli.py): each flag runs its step, in pipeline order; wrong combinations stop before any step.
The steps themselves are stand-ins that only record that they ran."""
from types import SimpleNamespace

import pytest

import cli


def args(**flags):
    base = dict(chunk=False, embed=False, load=False, query=False, chat=False, replace=False,
                chunk_type="markdown-split", question="Lights?", n_results=3)
    return SimpleNamespace(**{**base, **flags})


@pytest.fixture
def steps(monkeypatch):
    """Replaces every step cli.main can run with a recorder; the list of (step, args, kwargs) in call order."""
    done = []

    def recorder(name, result=None):
        def step(*args, **kwargs):
            done.append((name, args, kwargs))
            return result
        return step
    for name in ("chunk", "embed", "load", "query", "chat", "serve_chroma"):
        monkeypatch.setattr(cli, name, recorder(name))
    monkeypatch.setattr(cli, "package_index", recorder("package_index", ("sha256", {"total_chunks": 2})))
    return done


def test_the_steps_run_in_pipeline_order(steps):
    cli.main(args(chunk=True, embed=True, load=True, replace=True, query=True))
    assert [name for name, *_ in steps] == ["chunk", "embed", "load", "query"]
    assert steps[2][2] == {"replace": True}


@pytest.mark.parametrize("flags,message", [({}, "Choose"), ({"query": True, "replace": True}, "--replace requires --load")])
def test_wrong_flags_stop_before_any_step(steps, flags, message):
    with pytest.raises(ValueError, match=message):
        cli.main(args(**flags))
    assert steps == []


def test_serving_chroma_runs_alone(steps):
    cli.main(SimpleNamespace(serve_chroma=True))
    assert [name for name, *_ in steps] == ["serve_chroma"]


def test_packaging_never_overwrites_an_archive(steps, tmp_path):
    existing = tmp_path / "index.tar.gz"
    existing.write_bytes(b"old")
    with pytest.raises(ValueError, match="new --archive"):
        cli.main(SimpleNamespace(serve_chroma=False, package_index=True, source=tmp_path, archive=existing))
    cli.main(SimpleNamespace(serve_chroma=False, package_index=True, source=tmp_path, archive=tmp_path / "new.tar.gz"))
    assert [name for name, *_ in steps] == ["package_index"]
