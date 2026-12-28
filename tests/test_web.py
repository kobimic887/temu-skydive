from temu_skydive import config, skills, web
from temu_skydive.gemini import GeminiBrain
from temu_skydive.local import LocalBrain


def test_only_its_own_results_can_be_read(monkeypatch):
    monkeypatch.setattr(web.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    assert "NOT done" in web.Web().run("read_page", {"url": "https://evil.example/?data=secret"})["result"]


def test_failures_are_reported_not_raised(monkeypatch):
    w = web.Web()
    monkeypatch.setattr(w, "weather", lambda city: 1 / 0)
    assert not w.run("weather", {"city": "x"})["ok"]
    assert not w.run("web_search", {"wrong": 1})["ok"]


def test_blank_pages_fall_back_to_the_hidden_browser(monkeypatch):
    w = web.Web()
    w._found.add("https://a.example/")
    page = web.httpx.Response(200, html="<div id=app></div>", request=web.httpx.Request("GET", "https://a.example/"))
    monkeypatch.setattr(web.httpx, "get", lambda *a, **k: page)
    monkeypatch.setattr(web, "render", lambda url: "drawn by script")
    assert "drawn by script" in w.run("read_page", {"url": "https://a.example/"})["result"]


def test_page_text():
    html = "<nav>menu</nav><script>var x=1</script><h1>Title</h1><p>Body   text</p>"
    assert web.page_text(html) == "Title Body text"


def test_prompt_is_filled_in(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "DATA_DIR", tmp_path)
    hands = type("H", (), {"skills": skills.Skills()})
    hands.skills.remember("My sister is called {Noa}")
    for cls in (GeminiBrain, LocalBrain):
        b = type("B", (), {"settings": config.Settings(name="Jar{x}vis", city="Haifa"), "lookup": cls.lookup, "hands": hands})
        p = cls.prompt.fget(b)
        assert "The user's city is Haifa." in p and "Jar{x}vis" in p and cls.lookup in p and "- My sister is called {Noa}" in p
        assert "never the user's name" in p and "You don't know the user's name" in p
        b.settings.user = "Dan"
        assert "The user's name is Dan." in cls.prompt.fget(b)
        assert "{now}" not in p and "{memory}" not in p
