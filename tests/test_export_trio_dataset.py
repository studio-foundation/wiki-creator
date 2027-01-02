"""STU-547: entity-trio verdicts exported as a LoRA dataset, held out by book."""

import json
from pathlib import Path

import pytest
import yaml

from scripts.export_trio_dataset import export
from fixtures.trio_user_turn.capture import inlined_sources
from wiki_creator import studio_io
from wiki_creator.book_search import select_passages
from wiki_creator.lang import load_lang_config
from wiki_creator.registry import EntityRecord, Mention, Registry
from wiki_creator.trio_dataset import SLOTS, agent_path, book_examples, load_run_verdicts, system_prompt, user_turn

CAPTURED = Path(__file__).parent / "fixtures" / "trio_user_turn" / "captured.json"

DOROTHY_ALIVE = "Dorothy picked up the silver shoes and ran home."
WITCH_DIES = "Dorothy stared as the Wicked Witch melted away into a brown shapeless mass."
TOTO = "Toto barked at the scarecrow."
CHAPTERS = {"c1": f"{TOTO}\n\n{WITCH_DIES}", "c2": DOROTHY_ALIVE}


def _book(root, slug, verdicts, *, series="oz", chapters=CHAPTERS, invented_names=False):
    series_dir = root / "public_domain" / "baum" / series
    (series_dir / "books").mkdir(parents=True, exist_ok=True)
    yaml_path = series_dir / "books" / f"{slug}.yaml"
    yaml_path.write_text(
        yaml.safe_dump({"title": slug, "language": "en", "ner": {"invented_names": invented_names}}),
        encoding="utf-8",
    )
    processing = series_dir / "processing_output" / slug
    processing.mkdir(parents=True)
    registry = Registry(entities=[
        EntityRecord(
            entity_id=name.lower(), canonical_name=name, entity_type="PERSON", aliases=[name],
            mentions=[Mention(surface=name, chapter_id="c1", context=f"{name} was there.")],
        )
        for name in ("Dorothy", "Toto")
    ])
    (processing / "registry.json").write_text(json.dumps(registry.to_dict()), encoding="utf-8")
    (processing / "chapters.json").write_text(json.dumps({"chapters": chapters}), encoding="utf-8")
    (processing / "entity_status.json").write_text(
        json.dumps({"version": 3, "verdicts": verdicts}), encoding="utf-8"
    )
    return yaml_path, processing


def _by_entity(examples):
    return {e["entity"]: e for e in examples if e["slot"] == "status"}


def test_a_kept_verdict_is_one_chat_line_over_the_rebuilt_passages(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {"Dorothy": {"status": "alive", "quote": DOROTHY_ALIVE}})

    examples, stats = book_examples(yaml_path, processing, {})

    line = _by_entity(examples)["Dorothy"]
    system, user, assistant = line["messages"]
    assert [m["role"] for m in line["messages"]] == ["system", "user", "assistant"]
    assert system["content"] == system_prompt(SLOTS[0])
    passages = select_passages(CHAPTERS, {}, "Dorothy", ["Dorothy"], load_lang_config("en")["status_markers"])
    assert DOROTHY_ALIVE in [p["text"] for p in passages]
    assert user["content"] == user_turn({
        "book_title": "01-oz", "name": "Dorothy", "aliases": ["Dorothy"], "passages": passages,
        "prompt_fingerprint": studio_io.prompt_fingerprint([agent_path(SLOTS[0]), processing / "chapters.json"], {}),
    })
    assert json.loads(assistant["content"]) == {"status": "alive", "quote": DOROTHY_ALIVE}
    assert (line["book"], line["label"]) == ("01-oz", "kept")
    assert stats["status"]["kept"] == 1


def test_the_user_turn_is_byte_identical_to_the_message_studio_sent():
    captured = json.loads(CAPTURED.read_text(encoding="utf-8"))

    assert user_turn(captured["item"]) == captured["user_message"]


@pytest.mark.parametrize("slot", SLOTS, ids=lambda s: s.name)
def test_the_system_turn_is_byte_identical_to_the_message_studio_sent(slot):
    captured = json.loads(CAPTURED.read_text(encoding="utf-8"))

    served = captured["system_messages"][slot.name]
    for placeholder, text in inlined_sources(slot.name).items():
        assert served.count(placeholder) == 1
        served = served.replace(placeholder, text)
    assert system_prompt(slot) == served


def test_a_quote_missing_from_the_rebuilt_passages_is_dropped(tmp_path):
    yaml_path, processing = _book(
        tmp_path, "01-oz", {"Dorothy": {"status": "alive", "quote": "Dorothy waved from the old farmhouse."}}
    )

    examples, stats = book_examples(yaml_path, processing, {})

    assert "Dorothy" not in _by_entity(examples)
    assert stats["status"]["dropped_by_gate"] == 1


def test_a_quote_about_another_character_is_dropped(tmp_path):
    quote = "the Wicked Witch melted away into a brown shapeless mass."
    yaml_path, processing = _book(tmp_path, "01-oz", {"Dorothy": {"status": "deceased", "quote": quote}})

    examples, stats = book_examples(yaml_path, processing, {})

    assert "Dorothy" not in _by_entity(examples)
    assert stats["status"]["dropped_by_gate"] == 1


def test_a_roster_entity_with_no_stored_verdict_is_an_unknown_example(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {})

    examples, stats = book_examples(yaml_path, processing, {})

    toto = _by_entity(examples)["Toto"]
    assert json.loads(toto["messages"][2]["content"]) == {"status": "unknown"}
    assert toto["label"] == "unknown"
    assert stats["status"]["unknown"] == 2


def test_species_is_skipped_on_a_book_without_invented_names(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {})
    (processing / "entity_species.json").write_text(json.dumps({"verdicts": {}}), encoding="utf-8")

    examples, stats = book_examples(yaml_path, processing, {})

    assert "species" not in stats
    assert all(e["slot"] != "species" for e in examples)


def _run_log(runs, processing, results, ts="2099-01-01T00:00:00.000Z", verdict_ts="2000-01-01T00:00:00.000Z"):
    runs.mkdir(exist_ok=True)
    events = [
        {"event": "pipeline_start", "input": {"file_path": str(processing.parent.parent / "books" / f"{processing.name}.epub")}},
        {"event": "stage_complete", "stage": "entity-status-pre", "status": "success",
         "output": {"entities": [{"name": "Dorothy"}, {"name": "Toto"}]}},
        {"event": "stage_complete", "stage": "entity-status-verdict", "status": "success", "ts": verdict_ts,
         "output": {"results": results}},
        {"event": "stage_complete", "stage": "entity-status", "status": "success", "ts": ts},
    ]
    (runs / "run.jsonl").write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")


def test_a_newer_run_log_supplies_verdicts_abstentions_and_the_model(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {"Toto": {"status": "alive", "quote": TOTO}})
    _run_log(tmp_path / "runs", processing, [
        {"index": 0, "status": "success", "output": {"status": "alive", "quote": DOROTHY_ALIVE},
         "token_usage": {"by_model": {"local-model": {}}}},
        {"index": 1, "status": "failed"},
    ])

    examples, stats = book_examples(yaml_path, processing, load_run_verdicts(tmp_path / "runs", tmp_path))

    assert set(_by_entity(examples)) == {"Dorothy"}
    assert stats["status"]["source"] == "run"
    assert stats["status"]["models"] == ["local-model"]


def test_a_run_log_abstention_is_an_unknown_example(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {})
    _run_log(tmp_path / "runs", processing, [{"index": 0, "status": "success", "output": {"status": "unknown"}}])

    examples, _ = book_examples(yaml_path, processing, load_run_verdicts(tmp_path / "runs", tmp_path))

    assert _by_entity(examples)["Dorothy"]["label"] == "unknown"


def test_an_artifact_newer_than_the_run_log_wins(tmp_path):
    yaml_path, processing = _book(tmp_path, "01-oz", {})
    _run_log(tmp_path / "runs", processing, [{"index": 0, "status": "failed"}], ts="2000-01-01T00:00:00.000Z")

    _, stats = book_examples(yaml_path, processing, load_run_verdicts(tmp_path / "runs", tmp_path))

    assert stats["status"]["source"] == "artifact"


def test_the_eval_book_shares_no_entity_with_train(tmp_path):
    _book(tmp_path, "01-oz", {"Dorothy": {"status": "alive", "quote": DOROTHY_ALIVE}})
    _book(tmp_path, "02-oz", {"Dorothy": {"status": "alive", "quote": DOROTHY_ALIVE}})
    other = {"c1": "Alice fell down the hole.", "c2": "Alice woke up on the bank."}
    _, processing = _book(tmp_path, "01-alice", {}, series="alice", chapters=other)
    registry = Registry(entities=[EntityRecord(
        entity_id="alice", canonical_name="Alice", entity_type="PERSON", aliases=["Alice"],
        mentions=[Mention(surface="Alice", chapter_id="c1", context="Alice fell.")],
    )])
    (processing / "registry.json").write_text(json.dumps(registry.to_dict()), encoding="utf-8")
    out = tmp_path / "out"

    stats = export(tmp_path, tmp_path / "runs", out, "02-oz")

    train, held = (
        [json.loads(line) for line in (out / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        for name in ("train", "eval")
    )
    assert {e["book"] for e in held} == {"02-oz"}
    assert {e["entity"] for e in train} == {"Alice"}
    assert not {e["entity"] for e in train} & {e["entity"] for e in held}
    assert stats["dropped_shared_entity"] == 2
    assert json.loads((out / "stats.json").read_text(encoding="utf-8"))["eval_book"] == "02-oz"
