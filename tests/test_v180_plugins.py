"""v1.8 tests: the 30 new plugins (batches 1-5)."""
import asyncio
import importlib.util
import os
import tempfile
import time
from pathlib import Path

os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(prefix="tak-v18-")
APP = Path("/home/z/my-project/repos/TakGroq/main.py")
spec = importlib.util.spec_from_file_location("takgroq_v18", APP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ALL_PLUGINS = ["WorkspacePlugin", "WebPlugin", "GitHubPlugin", "GmailPlugin",
               "DevicePlugin", "TimePlugin", "MathPlugin", "TextPlugin",
               "RandomPlugin", "PasswordsPlugin", "ColorPlugin", "NotesPlugin",
               "TodosPlugin", "RemindersPlugin", "WeatherPlugin", "NewsPlugin",
               "WikipediaPlugin", "DictionaryPlugin", "TranslatePlugin",
               "CurrencyPlugin", "CryptoPlugin", "QrPlugin", "GeoPlugin",
               "HttpPlugin", "ShortenPlugin",
               "CalendarsPlugin", "EventsPlugin", "HabitsPlugin",
               "ExpensesPlugin", "SubscriptionsPlugin", "FlashcardsPlugin",
               "CountryPlugin", "BooksPlugin", "RecipesPlugin",
               "HolidaysPlugin", "NumbersPlugin", "GpaPlugin", "RegexPlugin",
               "HashesPlugin", "SubnetPlugin", "NetworkPlugin", "RssPlugin",
               "LoremPlugin", "DiffPlugin", "AnalysisPlugin", "FinancePlugin",
               "ShoppingPlugin", "HealthPlugin", "ChatsearchPlugin",
               "FunPlugin", "MusicPlugin", "SunmoonPlugin", "PrayersPlugin",
               "WorldPlugin", "BookmarksPlugin"]


class _FakePage:
    def update(self):
        pass


def make_app():
    app = object.__new__(m.TakApp)
    app.page = _FakePage()
    m._PAGE_REF[0] = app.page
    app.store = m.Store()
    app.store.prefs = app.store.load_prefs()
    app.prefs = app.store.prefs
    app.prefs.api_key = "gsk_test"
    app.models_cache = list(m.FALLBACK_MODELS)
    app.view = "chats"
    app.current_folder = ""
    app.current_chat_id = None
    app.chat_screen = None
    app.scheduler = m.Scheduler(app)
    app.plugins = m.PluginManager(app.store)
    for n in ALL_PLUGINS:
        app.plugins.register(getattr(m, n)())
    return app


def run(coro):
    return asyncio.run(coro)


def tool(app, pid, name, args):
    return run(app.plugins.execute(
        pid, name, args,
        m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))))


# ------------------------------------------------------------------ registry
def test_registry_55_plugins():
    app = make_app()
    assert len(app.plugins.all()) == 55
    man = app.plugins.manifest()
    names = {t["function"]["name"] for t in man}
    assert "calendars__date_convert" in names       # default ON
    assert "expenses__expense_add" in names
    assert "chatsearch__search_all_chats" in names
    assert "shopping__price_compare" in names
    for off in ("hashes", "fun", "music", "recipes", "prayers", "gpa",
                "subnet", "network", "rss", "lorem", "analysis", "finance",
                "books", "country", "holidays", "numbers", "flashcards",
                "subs", "bookmarks", "sunmoon", "world", "regex"):
        assert f"{off}__" not in names, off          # default OFF
    src = Path(APP).read_text("utf-8")
    pos = src.index("for _p in (WorkspacePlugin()")
    init = src[pos:src.index("load_external", pos)]
    for n in ALL_PLUGINS:
        assert f"{n}()" in init, n


# --------------------------------------------------------------- calendars
def test_calendars_convert():
    app = make_app()
    tr = tool(app, "calendars", "date_convert", {"date": "2026-12-22"})
    assert tr.ok and "2026-12-22 (Tuesday)" in tr.output
    assert "1405-10-01 Dey" in tr.output
    assert "1448-07-12" in tr.output           # tabular hijri
    tr = tool(app, "calendars", "date_convert", {"date": "1405-10-01"})
    assert tr.ok and "2026-12-22" in tr.output
    tr = tool(app, "calendars", "date_convert",
              {"date": "1448-07-12", "from_cal": "hijri"})
    assert tr.ok and "2026-12-22" in tr.output
    tr = tool(app, "calendars", "date_convert", {"date": "2024-03-20"})
    assert "1403-01-01 Farvardin" in tr.output
    tr = tool(app, "calendars", "date_convert", {"date": "99-13-99"})
    assert not tr.ok


def test_calendars_month_and_age():
    app = make_app()
    tr = tool(app, "calendars", "calendar_month",
              {"year": "1405", "month": "10", "calendar": "jalali"})
    assert tr.ok and "Dey 1405" in tr.output and "Sa Su Mo" in tr.output
    assert " 1  2  3  4" in tr.output
    assert "26 27 28 29 30" in tr.output
    tr = tool(app, "calendars", "calendar_month",
              {"year": "2026", "month": "12"})
    assert tr.ok and "December 2026" in tr.output
    tr = tool(app, "calendars", "calendar_month",
              {"year": "2026", "month": "13"})
    assert not tr.ok
    tr = tool(app, "calendars", "age_calc", {"birthdate": "1990-06-15"})
    assert tr.ok and "36 years" in tr.output and "Next birthday" in tr.output
    tr = tool(app, "calendars", "age_calc", {"birthdate": "2070-01-01"})
    assert not tr.ok


def test_calendars_math_anchors():
    import datetime as dt
    assert m._g2j(2013, 1, 10) == (1391, 10, 21)
    assert m._j2g(1391, 10, 21) == (2013, 1, 10)
    d = dt.date(2000, 1, 1)
    while d < dt.date(2060, 1, 1):
        j = m._g2j(d.year, d.month, d.day)
        assert m._j2g(*j) == (d.year, d.month, d.day)
        h = m._g2h(d.year, d.month, d.day)
        assert m._h2g(*h) == (d.year, d.month, d.day)
        d += dt.timedelta(days=1)
    hy, hm, hd = m._g2h(2024, 7, 7)
    assert (hy, hm, hd) in ((1446, 1, 1), (1446, 1, 2), (1445, 12, 30))


# ----------------------------------------------------------------- events
def test_events_roundtrip():
    app = make_app()
    tr = tool(app, "events", "event_add",
              {"name": "Trip to Shiraz", "date": "2027-04-02"})
    assert tr.ok and tr.data["id"]
    eid = tr.data["id"]
    tr = tool(app, "events", "events_list", {})
    assert "Trip to Shiraz" in tr.output and "in " in tr.output
    tr = tool(app, "events", "event_add", {"name": "x", "date": "bad"})
    assert not tr.ok
    tr = tool(app, "events", "event_remove", {"id": eid})
    assert tr.ok
    tr = tool(app, "events", "events_list", {})
    assert "Shiraz" not in tr.output


# ----------------------------------------------------------------- habits
def test_habits_and_streaks():
    app = make_app()
    tool(app, "habits", "habit_add", {"name": "Reading"})
    tr = tool(app, "habits", "habit_checkin", {"name": "Reading"})
    assert tr.ok and "done on" in tr.output
    yesterday = (m._dt.date.today() - m._dt.timedelta(days=1)).isoformat()
    tr = tool(app, "habits", "habit_checkin",
              {"name": "Reading", "date": yesterday})
    assert tr.ok
    tr = tool(app, "habits", "habits_log", {})
    assert "Reading: 2 check-ins, streak 2 days" in tr.output
    tr = tool(app, "habits", "habit_remove", {"name": "Reading"})
    assert tr.ok
    tr = tool(app, "habits", "habits_log", {})
    assert "No habits" in tr.output
    assert m._habit_streak([]) == 0


# --------------------------------------------------------------- expenses
def test_expenses_budget():
    app = make_app()
    tr = tool(app, "expenses", "expense_add",
              {"amount": "12.5", "category": "food", "note": "lunch"})
    assert tr.ok
    tool(app, "expenses", "expense_add",
         {"amount": "30", "category": "transport"})
    mm = m._dt.date.today().strftime("%Y-%m")
    tr = tool(app, "expenses", "expense_list", {})
    assert "food" in tr.output and "30.00" in tr.output
    tr = tool(app, "expenses", "expense_summary", {})
    assert tr.ok and "42.50" in tr.output and "food" in tr.output
    tool(app, "expenses", "budget_set", {"amount": "40"})
    tr = tool(app, "expenses", "expense_summary", {})
    assert "Budget 40.00" in tr.output and "OVER" in tr.output
    tr = tool(app, "expenses", "expense_summary", {"month": "2020-01"})
    assert "No expenses in 2020-01" in tr.output
    tr = tool(app, "expenses", "expense_add", {"amount": "-5", "category": "x"})
    assert not tr.ok


# -------------------------------------------------------------------- subs
def test_subscriptions():
    app = make_app()
    tool(app, "subs", "sub_add", {"name": "Music app", "cost": "11.99",
                                   "cycle": "monthly"})
    tool(app, "subs", "sub_add", {"name": "Cloud storage", "cost": "120",
                                   "cycle": "yearly"})
    tr = tool(app, "subs", "subs_list", {})
    assert tr.ok and "11.99" in tr.output
    assert "10.00/mo" in tr.output          # 120/12
    assert "21.99 per month" in tr.output   # 11.99 + 10.00
    sid = tr.output.split("[")[1].split("]")[0]
    tr = tool(app, "subs", "sub_remove", {"id": sid})
    assert tr.ok


# -------------------------------------------------------------- flashcards
def test_flashcards_quiz_flow():
    app = make_app()
    tool(app, "flashcards", "card_add",
         {"front": "Capital of Iran", "back": "Tehran"})
    tool(app, "flashcards", "card_add",
         {"front": "2 + 2", "back": "4"})
    tr = tool(app, "flashcards", "cards_quiz", {"n": "2"})
    assert tr.ok and "Tehran" not in tr.output.split("Ask these")[0]
    cap_id = next(l.split("[id ")[1].split("]")[0]
                  for l in tr.output.splitlines() if "Capital of Iran" in l)
    tr = tool(app, "flashcards", "card_check",
              {"id": cap_id, "user_answer": "tehran"})
    assert tr.ok and tr.data["correct"] is True
    tr = tool(app, "flashcards", "card_check",
              {"id": cap_id, "user_answer": "Paris"})
    assert "Not quite" in tr.output
    tr = tool(app, "flashcards", "cards_list", {})
    assert "Capital of Iran → Tehran" in tr.output


# -------------------------------------------------- canned network plugins
def test_canned_network_plugins():
    app = make_app()

    canned = {
        "worldbank.org/v2/country?": (200, [{}, [
            {"id": "IRN", "iso2Code": "IR", "name": "Iran, Islamic Rep.",
             "capitalCity": "Tehran",
             "region": {"value": "Middle East & North Africa"},
             "incomeLevel": {"value": "Upper middle income"},
             "latitude": "35.7", "longitude": "51.4"},
            {"id": "WLD", "iso2Code": "1W", "name": "World",
             "capitalCity": "", "region": {"value": "Aggregates"},
             "incomeLevel": {"value": "Aggregates"}}]]),
        "indicator/SP.POP.TOTL": (200, [{}, [
            {"date": "2025", "value": 89172767}]]),
        "openlibrary": (200, {"docs": [
            {"title": "The Little Prince",
             "author_name": ["Antoine de Saint-Exupéry"],
             "first_publish_year": 1943,
             "first_sentence": ["Once when I was six years old…"]}]}),
        "themealdb": (200, {"meals": [
            {"idMeal": "52795", "strMeal": "Chicken Handi",
             "strArea": "Indian", "strCategory": "Chicken",
             "strIngredient1": "Chicken", "strMeasure1": "500g",
             "strIngredient2": "Ginger", "strMeasure2": "1tsp",
             "strInstructions": "Step one.\n\nStep two.",
             "strYoutube": "https://youtu.be/x"}]}),
        "lookup.php": (200, {"meals": [
            {"idMeal": "52795", "strMeal": "Chicken Handi",
             "strArea": "Indian", "strCategory": "Chicken",
             "strIngredient1": "Chicken", "strMeasure1": "500g",
             "strInstructions": "Step one.\n\nStep two.",
             "strYoutube": "https://youtu.be/x"}]}),
        "nager": (200, [{"date": "2026-01-01", "localName": "Neujahr",
                         "name": "New Year's Day"}]),
        "numbersapi": (200, {"text": "42 is the answer to life."}),
        "jokeapi": (200, {"error": False, "type": "twopart",
                          "setup": "Why did the chicken cross?",
                          "delivery": "To get to the other side."}),
        "zenquotes": (200, [{"q": "Stay hungry.", "a": "Steve Jobs"}]),
        "opentdb": (200, {"results": [{
            "category": "General", "difficulty": "easy",
            "question": "2+2?", "correct_answer": "Four",
            "incorrect_answers": ["Three", "Five"]}]}),
        "itunes": (200, {"results": [
            {"trackName": "Tataloo", "artistName": "Artist",
             "collectionName": "Album",
             "previewUrl": "https://x/audio.m4a"}]}),
        "ipify": (200, {"ip": "8.8.8.8"}),
        "sunrise-sunset": (200, {"results": {
            "sunrise": "2026-12-22T03:00:00+00:00",
            "sunset": "2026-12-22T17:30:00+00:00",
            "day_length": 52200, "solar_noon": "2026-12-22T10:15:00+00:00"}}),
        "aladhan": (200, {"data": {
            "timings": {"Fajr": "05:12 (TST)", "Dhuhr": "12:04 (TST)",
                        "Asr": "15:05 (TST)", "Maghrib": "17:26 (TST)",
                        "Isha": "18:45 (TST)"},
            "date": {"readable": "22 Dec 2026"}}}),
    }
    orig = m._http_json

    def fake_json(url, timeout=12, headers=None, retry_rate_limited=True):
        for key, val in canned.items():
            if key in url:
                return val
        return 404, "no"

    m._http_json = fake_json
    m._geocode_first = lambda place: ("32.65", "51.67", "Isfahan, Iran")
    try:
        tr = tool(app, "country", "country_info", {"name": "Iran"})
        assert tr.ok and "Tehran" in tr.output
        assert "89,172,767" in tr.output and "(2025)" in tr.output
        assert "Upper middle income" in tr.output and "35.7" in tr.output
        tr = tool(app, "country", "country_info", {"name": "Atlantis"})
        assert not tr.ok
        tr = tool(app, "books", "book_search", {"query": "little prince"})
        assert tr.ok and "The Little Prince" in tr.output
        assert "1943" in tr.output
        tr = tool(app, "recipes", "recipe_search", {"query": "chicken handi"})
        assert tr.ok and "Chicken Handi [52795]" in tr.output
        tr = tool(app, "recipes", "recipe_get", {"id": "52795"})
        assert tr.ok and "Chicken: 500g" in tr.output
        assert "Step one." in tr.output and "youtu.be" in tr.output
        tr = tool(app, "holidays", "holidays", {"country": "Germany",
                                                "year": "2026"})
        assert tr.ok and "New Year's Day" in tr.output
        tr = tool(app, "numbers", "number_fact", {"value": "42"})
        assert tr.ok and "answer to life" in tr.output
        tr = tool(app, "fun", "joke", {})
        assert tr.ok and "cross?" in tr.output and "other side" in tr.output
        tr = tool(app, "fun", "quote", {})
        assert tr.ok and "Steve Jobs" in tr.output
        tr = tool(app, "fun", "trivia", {})
        assert tr.ok and "2+2?" in tr.output and "Correct" in tr.output
        tr = tool(app, "music", "music_search", {"query": "tataloo"})
        assert tr.ok and "preview" in tr.output
        tr = tool(app, "network", "public_ip", {})
        assert tr.ok and "8.8.8.8" in tr.output
        tr = tool(app, "sunmoon", "sun_times", {"place": "Isfahan"})
        assert tr.ok and "Day length 14h 30m" in tr.output
        tr = tool(app, "prayers", "prayer_times",
                  {"city": "Isfahan", "country": "Iran"})
        assert tr.ok and "Fajr: 05:12" in tr.output and "Isha: 18:45" in tr.output
    finally:
        m._http_json = orig
        # _geocode_first restored from module
        import importlib
        m._geocode_first = m.__dict__.get("_geocode_first")


# -------------------------------------------------------- pure logic tools
def test_numbers_tools():
    app = make_app()
    tr = tool(app, "numbers", "roman_numeral", {"value": "2026"})
    assert tr.ok and tr.output.endswith("MMXXVI")
    tr = tool(app, "numbers", "roman_numeral", {"value": "mmxxvi"})
    assert tr.ok and tr.output.endswith("2026")
    tr = tool(app, "numbers", "roman_numeral", {"value": "VV"})
    assert not tr.ok
    tr = tool(app, "numbers", "base_convert",
              {"value": "255", "from_base": "10", "to_base": "16"})
    assert tr.ok and tr.output.endswith("ff (base 16)")
    tr = tool(app, "numbers", "base_convert",
              {"value": "0xff", "from_base": "16", "to_base": "2"})
    assert tr.ok and "11111111" in tr.output
    tr = tool(app, "numbers", "base_convert",
              {"value": "xyz", "from_base": "10", "to_base": "2"})
    assert not tr.ok
    tr = tool(app, "numbers", "roman_numeral", {"value": "4000"})
    assert not tr.ok


def test_gpa_tools():
    app = make_app()
    tr = tool(app, "gpa", "gpa_calc", {"courses": "A:3, B+:4, C:2"})
    assert tr.ok and tr.data["gpa"] == 3.24
    tr = tool(app, "gpa", "gpa_calc", {"courses": "Z:3"})
    assert not tr.ok
    tr = tool(app, "gpa", "grade_needed",
              {"current": "78", "target": "85", "final_weight": "40"})
    assert tr.ok and tr.data["needed"] == 95.5
    tr = tool(app, "gpa", "grade_needed",
              {"current": "60", "target": "90", "final_weight": "30"})
    assert tr.ok and "not reachable" in tr.output


def test_regex_tools():
    app = make_app()
    tr = tool(app, "regex", "regex_test",
              {"pattern": "[0-9]+", "text": "a12 b345 6"})
    assert tr.ok and tr.data["matches"] == 3 and "'12' at 1-3" in tr.output
    tr = tool(app, "regex", "regex_test", {"pattern": "(unclosed", "text": "x"})
    assert not tr.ok and "Invalid regex" in tr.output
    tr = tool(app, "regex", "regex_test",
              {"pattern": "zzz", "text": "abc"})
    assert tr.ok and "No matches" in tr.output
    tr = tool(app, "regex", "regex_replace",
              {"pattern": "[aeiou]", "replacement": "*", "text": "banana"})
    assert tr.ok and tr.output == "b*n*n*"


def test_hashes_tools():
    app = make_app()
    tr = tool(app, "hashes", "uuid_generate", {"count": "2"})
    assert tr.ok and len(tr.output.splitlines()) == 2
    import uuid as _uu
    assert all(_uu.UUID(x) for x in tr.output.splitlines())
    tr = tool(app, "hashes", "uuid_generate", {"version": "5", "name": "takgroq.com"})
    assert tr.ok and str(_uu.UUID(tr.output)) == tr.output
    tr = tool(app, "hashes", "hash_text", {"text": "hello", "algo": "md5"})
    assert "5d41402abc4b2a76b9719d911017c592" in tr.output
    tr = tool(app, "hashes", "hash_text", {"text": "hello", "algo": "sha256"})
    assert "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824" in tr.output
    tr = tool(app, "hashes", "hash_text", {"text": "x", "algo": "rot13"})
    assert not tr.ok
    tr = tool(app, "hashes", "token_generate", {"bytes_": "16"})
    assert tr.ok and len(tr.output) == 32        # hex of 16 bytes


def test_subnet_tool():
    app = make_app()
    tr = tool(app, "subnet", "subnet_info", {"cidr": "192.168.1.0/24"})
    assert tr.ok and tr.data["hosts"] == 254
    assert "255.255.255.0" in tr.output
    assert "192.168.1.254" in tr.output
    tr = tool(app, "subnet", "subnet_info", {"cidr": "10.0.5.7/22"})
    assert tr.ok and tr.data["hosts"] == 1022
    tr = tool(app, "subnet", "subnet_info", {"cidr": "999.0.0.0/8"})
    assert not tr.ok
    tr = tool(app, "subnet", "subnet_info", {"cidr": "192.168.1.5"})
    assert tr.ok and "/24" in tr.output


def test_lorem_tool():
    app = make_app()
    tr = tool(app, "lorem", "lorem_ipsum", {"count": "4"})
    assert tr.ok and len(tr.output.split(". ")) == 4
    tr = tool(app, "lorem", "lorem_ipsum", {"count": "2", "as_paragraph": True})
    assert tr.ok


def test_diff_and_analysis():
    app = make_app()
    tr = tool(app, "diff", "text_diff",
              {"old_text": "a\nb\nc", "new_text": "a\nB\nc"})
    assert tr.ok and tr.data["changes"] == 2 and "-b" in tr.output
    tr = tool(app, "diff", "text_diff", {"old_text": "x", "new_text": "x"})
    assert tr.ok and "identical" in tr.output
    tr = tool(app, "analysis", "text_similarity",
              {"text_a": "same text", "text_b": "same text"})
    assert tr.ok and tr.data["similarity"] == 100
    tr = tool(app, "analysis", "text_similarity",
              {"text_a": "alpha", "text_b": "omega"})
    assert tr.ok and tr.data["similarity"] < 30
    tr = tool(app, "analysis", "word_frequency",
              {"text": "the cat and the cat and the dog"})
    assert tr.ok and tr.output.startswith("cat × 2")


def test_finance_tools():
    app = make_app()
    tr = tool(app, "finance", "loan_payment",
              {"principal": "1000", "annual_rate_pct": "0", "years": "1"})
    assert tr.ok and "83.33" in tr.output
    tr = tool(app, "finance", "loan_payment",
              {"principal": "100000", "annual_rate_pct": "12", "years": "10"})
    assert tr.ok and abs(tr.data["monthly"] - 1434.71) < 0.01
    tr = tool(app, "finance", "compound_interest",
              {"principal": "1000", "annual_rate_pct": "12", "years": "1"})
    assert tr.ok and "1,126.83" in tr.output
    tr = tool(app, "finance", "savings_goal",
              {"target": "12000", "years": "2"})
    assert tr.ok and "500.00 monthly" in tr.output


def test_shopping_tools():
    app = make_app()
    tr = tool(app, "shopping", "price_compare",
              {"a_price": "2.99", "a_qty": "1.5",
               "b_price": "3.79", "b_qty": "5", "unit": "L"})
    assert tr.ok and tr.data["best"] == "B"
    tr = tool(app, "shopping", "tip_split",
              {"bill": "84.5", "tip_pct": "10", "people": "4"})
    assert tr.ok and "92.95" in tr.output and "23.24" in tr.output
    tr = tool(app, "shopping", "discount_calc",
              {"price": "200", "discount_pct": "25", "extra_pct": "10"})
    assert tr.ok and "135.00" in tr.output and "65.00" in tr.output


def test_health_tools():
    app = make_app()
    tr = tool(app, "health", "bmi", {"weight_kg": "72", "height_cm": "175"})
    assert tr.ok and tr.data["bmi"] == 23.5 and "normal" in tr.output
    tr = tool(app, "health", "bmi", {"weight_kg": "120", "height_cm": "170"})
    assert "obese" in tr.output
    tr = tool(app, "health", "bmr_calories",
              {"weight_kg": "72", "height_cm": "175", "age": "30",
               "sex": "male", "activity": "moderate"})
    assert tr.ok and "1,669" in tr.output and "2,587" in tr.output
    tr = tool(app, "health", "bmr_calories",
              {"weight_kg": "72", "height_cm": "175", "age": "30",
               "sex": "female", "activity": "moderate"})
    assert "1,503" in tr.output
    tr = tool(app, "health", "water_intake", {"weight_kg": "70"})
    assert tr.ok and "~2.3 L" in tr.output


def test_chatsearch():
    app = make_app()
    chat = m.Chat(id="cs1", title="Passwords talk",
                  created=time.time(), updated=time.time())
    chat.messages.append(m.Msg(role="assistant",
                               content="The deployment password is hunter2."))
    app.store.save_chat(chat)
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("cs1"))
    tr = run(app.plugins.execute("chatsearch", "search_all_chats",
                                 {"query": "hunter2"}, ctx))
    assert tr.ok and "Passwords talk" in tr.output and "hunter2" in tr.output
    tr = run(app.plugins.execute("chatsearch", "search_all_chats",
                                 {"query": "zzz-not-there"}, ctx))
    assert "Nothing found" in tr.output
    tr = run(app.plugins.execute("chatsearch", "search_all_chats",
                                 {"query": "h"}, ctx))
    assert not tr.ok


def test_world_clock():
    app = make_app()
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
    tr = run(app.plugins.execute("world", "world_clock",
                                 {"cities": "Tehran, London, Tokyo"}, ctx))
    if m._ZoneInfo is not None:
        assert tr.ok and "Tehran:" in tr.output and "Tokyo:" in tr.output
        assert "unknown time zone" not in tr.output
    tr = run(app.plugins.execute("world", "world_clock", {"cities": "x"}, ctx))
    assert tr.ok and "unknown time zone" in tr.output
    tr = run(app.plugins.execute("world", "world_clock", {"cities": ""}, ctx))
    assert not tr.ok


def test_moon_phase():
    app = make_app()
    ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
    tr = run(app.plugins.execute("sunmoon", "moon_phase",
                                 {"date": "2000-01-06"}, ctx))
    assert tr.ok and tr.data["phase"] == "New moon"
    tr = run(app.plugins.execute("sunmoon", "moon_phase",
                                 {"date": "2000-01-21"}, ctx))
    assert tr.ok and tr.data["phase"] == "Full moon"
    tr = run(app.plugins.execute("sunmoon", "moon_phase", {"date": "junk"}, ctx))
    assert not tr.ok


def test_bookmarks_roundtrip():
    app = make_app()
    tr = tool(app, "bookmarks", "bookmark_add",
              {"url": "https://github.com/aliattack1/TakGroq",
               "title": "TakGroq repo"})
    assert tr.ok
    bid = tr.data["id"]
    tr = tool(app, "bookmarks", "bookmark_add", {"url": "not a url"})
    assert not tr.ok
    tr = tool(app, "bookmarks", "bookmarks_list", {})
    assert "TakGroq repo" in tr.output
    tr = tool(app, "bookmarks", "bookmark_remove", {"id": bid})
    assert tr.ok
    tr = tool(app, "bookmarks", "bookmarks_list", {})
    assert "TakGroq repo" not in tr.output


def test_pwned_check():
    app = make_app()
    import hashlib as _hl
    pw = "password123"
    sha1 = _hl.sha1(pw.encode()).hexdigest().upper()
    range_body = "ABCD:5\n" + sha1[5:] + ":38212\nZZZZ:2"
    orig = m._http_json
    m._http_json = lambda url, timeout=12, headers=None, retry_rate_limited=True: (
        200, range_body if "/range/" in url else (404, "no"))
    try:
        ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
        tr = run(app.plugins.execute("passwords", "pwned_check",
                                     {"text": pw}, ctx))
        assert tr.ok and tr.data["pwned"] is True
        assert "38,212" in tr.output
        tr = run(app.plugins.execute("passwords", "pwned_check",
                                     {"text": "unique-never-breached-x9"}, ctx))
        assert tr.ok and tr.data["pwned"] is False
        assert "not found in any known breach" in tr.output
    finally:
        m._http_json = orig


def test_rss_reader():
    app = make_app()
    rss = ("<?xml version='1.0'?><rss><channel><title>T</title>"
           "<item><title>Post one</title><link>https://x/1</link>"
           "<pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate></item>"
           "<item><title>Post two</title><link>https://x/2</link>"
           "<pubDate>Mon, 21 Dec 2026 09:00:00 GMT</pubDate></item>"
           "</channel></rss>")
    orig = m._http_bytes
    m._http_bytes = lambda url, timeout=20: (
        200, rss.encode("utf-8") if "feed" in url else (404, b""))
    try:
        ctx = m.ToolContext(app=app, ws_root=app.store.workspace_for("t1"))
        tr = run(app.plugins.execute("rss", "rss_read",
                                     {"url": "https://example.com/feed"}, ctx))
        assert tr.ok and "Post one" in tr.output and "https://x/1" in tr.output
        tr = run(app.plugins.execute("rss", "rss_read",
                                     {"url": "https://example.com/none"}, ctx))
        assert not tr.ok
    finally:
        m._http_bytes = orig
