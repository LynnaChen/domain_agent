from concurrent.futures import ThreadPoolExecutor

from radar5.retrieval.business_store import RadarStore


def test_article_allowance_is_shared_by_attempts_and_respected_under_contention(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_ARTICLE_LIFETIME_CALLS", "3")
    url = "sqlite:///" + (tmp_path / "allowance.sqlite").as_posix()
    store = RadarStore(url)
    store.initialize()
    assert store.reserve_calls("march", 2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: store.reserve_calls("march", 1), range(4)))
    assert sum(results) == 1
    store.engine.dispose()
    restarted = RadarStore(url)
    assert restarted.available_calls("march", 20) == 0
    assert not restarted.reserve_calls("march", 1)
    assert restarted.available_calls("july", 20) == 3
    restarted.engine.dispose()
