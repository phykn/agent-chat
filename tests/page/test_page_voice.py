"""The microphone beside the box (webkit.py). The app that listens is played."""
import re

LISTENS = "return document.getElementById('speak').ariaPressed"
BOX = "return [text.value, text.selectionStart]"


def begin(page, told="return null"):
    """Presses the microphone, and the app says that it listens. Returns the number."""
    page.click("#speak")
    asked = page.js(told) or page.told("listen")
    page.js(f"agentChat.hears({asked['id']}, '', 'on')")
    return asked["id"]


def test_what_is_said_comes_into_the_box_while_the_owner_speaks(chat):
    page = chat.open()
    before = len(chat.get()["messages"])
    page.click("#speak")
    asked = page.told("listen")
    assert asked["language"] == "ko-KR"
    page.js(f"agentChat.hears({asked['id']}, '', 'on')")
    page.until("return text.placeholder", re.compile("듣고 있어요"))
    for said in ("시험을", "시험을 돌려", "시험을 돌려 줘."):
        page.js(f"agentChat.hears({asked['id']}, '{said}', 'on')")
        assert page.js(BOX) == [said, len(said)]
    page.click("#speak")
    assert page.told("listen") is False
    # The last words come after the button.
    page.js(f"agentChat.hears({asked['id']}, '시험을 돌려 줘. 고마워.', '')")
    assert page.js(BOX)[0] == "시험을 돌려 줘. 고마워." and page.js(LISTENS) == "false"
    # Only the owner sends it.
    assert len(chat.get()["messages"]) == before
    page.click("#send")
    page.shows(".own", "시험을 돌려 줘. 고마워.")
    assert page.js("return text.value") == ""


def test_what_is_said_comes_where_the_cursor_stands(chat):
    page = chat.open()
    page.type("@web 부탁해")
    page.js("text.setSelectionRange(4, 4)")
    id = begin(page)
    page.js(f"agentChat.hears({id}, '배포를', 'on')")
    assert page.js(BOX) == ["@web 배포를 부탁해", 8]
    page.shows("#aim", "^web에게$")
    page.js(f"agentChat.hears({id}, '', '')")
    assert page.js(BOX) == ["@web 부탁해", 4]


def test_what_the_owner_does_meanwhile_counts_more_than_what_is_heard(chat):
    page = chat.open()
    late = "agentChat.hears({}, '늦은 말', 'on')"
    # Typing.
    id = begin(page)
    page.js(f"agentChat.hears({id}, '안녕', 'on')")
    page.type("!")
    page.js(late.format(id))
    assert [page.js("return text.value"), page.js(LISTENS), page.told("listen")] == ["안녕!", "false", False]
    # Sending.
    id = begin(page)
    page.press("Enter")
    page.shows(".own", "안녕!")
    page.js(late.format(id))
    assert page.js("return text.value") == ""
    # Another view.
    id = begin(page)
    page.click(".row", "novel")
    page.js(late.format(id))
    assert [page.js("return text.value"), page.js(LISTENS), page.told("listen")] == ["", "false", False]
    # Esc only stops it, and stays in the view.
    id = begin(page)
    page.press("Escape")
    page.shows("#aim", "^novel에게$")
    page.js(f"agentChat.hears({id}, '끝말', '')")
    assert page.js("return text.value") == "끝말"


def test_the_owner_hears_why_it_does_not_listen(chat):
    page = chat.open()
    for how, why in (("none", "마이크가 없어요"), ("denied", "시스템 설정"), ("off", "받아쓰기가 꺼져"), ("something", "잘 못 들었어요")):
        page.click("#speak")
        page.js(f"agentChat.hears({page.told('listen')['id']}, '', '{how}')")
        page.shows("#asks", why)
        assert page.js(LISTENS) == "false"
    begin(page)
    assert page.js("return asks.innerText") == ""


def test_the_microphone_is_there_only_where_the_app_can_listen(chat):
    hidden = "return document.getElementById('speak').hidden"
    assert chat.open(app=False).js(hidden) is True
    # A version of the phone's app from before.
    assert chat.phone("delete agentPhone.canListen;").js(hidden) is True
    assert chat.phone("window.isOldAndroid = true;").js(hidden) is True
    page = chat.phone()
    id = begin(page, "return toldPhone.findLast((one) => one.listen)?.listen")
    page.js(f"agentChat.hears({id}, '핸드폰에서 말해요', 'on')")
    assert page.js("return text.value") == "핸드폰에서 말해요"
    # Its keyboard does not come up for that, and Back stops it first.
    assert page.js("return document.activeElement === text") is False
    assert page.js("return agentPhonePage.back()") is True
    assert page.js("return toldPhone.at(-1)") == {"listen": False}
    page.js(f"agentChat.hears({id}, '핸드폰에서 말해요', 'denied')")
    page.shows("#asks", "핸드폰 설정")


def test_bars_show_how_loud_the_owner_speaks_and_all_can_be_taken_back(chat):
    # How high the bar at the right is, and one further left.
    bars = """
        const pen = wave.getContext("2d"), high = (from) => {
          const { data, width } = pen.getImageData(Math.floor((wave.clientWidth - from) * devicePixelRatio), 0, 1, wave.height);
          return data.filter((one, i) => i % 4 === 3 && one > 100).length / devicePixelRatio;
        };
        return [high(1.5), high(7.5)]"""
    for page, told in ((chat.open(), "return null"), (chat.phone(), "return toldPhone.findLast((one) => one.listen)?.listen")):
        assert page.js("return [wave.hidden, unsay.hidden]") == [True, True]
        page.js("text.value = '먼저 쓴 글'; text.oninput()")
        id = begin(page, told)
        page.js(f"agentChat.loud({id}, 1); agentChat.loud({id}, 0)")
        quiet, loud = page.js(bars)
        assert quiet <= 4 and loud > 18
        # The text stands above the bars, and nothing leaves the box.
        page.js(f"agentChat.hears({id}, '그리고 말한 글', 'on')")
        assert page.js("""
            const [up, low, all] = [text, wave, form].map((one) => one.getBoundingClientRect());
            return [up.bottom <= low.top + 1, low.bottom <= all.bottom, low.width > 100, send.getBoundingClientRect().right <= all.right]""") == [True] * 4
        page.click("#unsay")
        page.js(f"agentChat.hears({id}, '늦은 말', ''); agentChat.loud({id}, 1)")
        assert page.js("return [text.value, wave.hidden, unsay.hidden]") == ["먼저 쓴 글", True, True]
