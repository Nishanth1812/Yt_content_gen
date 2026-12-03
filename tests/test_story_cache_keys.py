from core.cache_keys import cache_key


def test_canonical_key_order():
    assert cache_key(a=1, b=2) == cache_key(b=2, a=1)


def test_identical_inputs_are_deterministic():
    inputs = {"provider": "gemini", "model": "m1", "prompt_version": "v2"}
    assert cache_key(**inputs) == cache_key(**inputs)


def test_each_prompt_input_invalidates():
    base = {
        "provider": "gemini",
        "model": "m1",
        "prompt": "Write a story",
        "prompt_version": "v2",
        "archetype": "apple",
        "trends": ["gym"],
        "style_document_hash": "style-a",
        "constraints": {"min_words": 45, "max_words": 110},
        "originality_context": ["old concept"],
        "used_concepts": ["used concept"],
    }
    for key, value in (
        ("provider", "openai"),
        ("model", "m2"),
        ("prompt", "Write a different story"),
        ("prompt_version", "v3"),
        ("archetype", "banana"),
        ("trends", ["dance"]),
        ("style_document_hash", "style-b"),
        ("constraints", {"min_words": 50, "max_words": 110}),
        ("originality_context", ["new concept"]),
        ("used_concepts", ["different used concept"]),
    ):
        changed = dict(base)
        changed[key] = value
        assert cache_key(**changed) != cache_key(**base), key


def test_cache_schema_version_invalidates_old_format():
    assert cache_key(cache_schema_version=1, prompt="x") != cache_key(
        cache_schema_version=2, prompt="x"
    )
