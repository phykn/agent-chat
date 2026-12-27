package chat.agent.phone

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.File

class WordsTest {
    @Test
    fun offersWhatThePageOffers() {
        val cases = JSONArray(File("../../tests/support/questions.json").readText())
        for (i in 0 until cases.length()) cases.getJSONObject(i).run {
            val picks = getJSONArray("picks").let { List(it.length(), it::getString) }
            assertEquals(getString("text"), if (getBoolean("yes")) listOf("yes") else picks, Words.choices(getString("text"), "yes"))
        }
    }

    @Test
    fun aNotificationShowsNoMarks() {
        assertEquals("Now?", Words.plain("@owner **Now**?"))
        assertEquals("Done\nSee the page\n• one", Words.plain("**Done**\nSee [the page](https://a.b)\n- one `/tmp/x.png`"))
        assertEquals("시험 결과\n이름 · 앞 · 뒤\n로그인 · 910 ms · 240 ms\nnpm test로 다시 볼 수 있어요.",
            Words.plain("## 시험 결과\n\n| 이름 | 앞 | 뒤 |\n|---|---|---|\n| 로그인 | 910 ms | 240 ms |\n\n`npm test`로 다시 볼 수 있어요."))
        assertEquals("이대로 올릴까요?\n• 지금 올리기\n• 내일 아침\n1. 하나", Words.plain("@owner 이대로 **올릴까요?**\n- 지금 올리기\n* [ ] 내일 [아침](https://example.com/a)\n1. 하나"))
        assertEquals("표지를 그렸어요.", Words.plain("표지를 그렸어요.\n\n`/Users/me/a b/cover one.png`\n/tmp/x/two.JPG"))
        assertEquals("", Words.plain("~/pictures/cover.webp"))
        assertEquals("고쳤어요.\n다시 돌려 보세요.", Words.plain("고쳤어요.\n```sh\nnpm test\n```\n다시 돌려 보세요."))
        assertEquals("npm test", Words.plain("```\nnpm test\n```"))
        assertEquals("a__b.py에서 2 * 3 * 4가 정말 틀렸어요.", Words.plain("`a__b.py`에서 2 * 3 * 4가 *정말* **틀렸어요**."))
    }

    @Test
    fun aPictureHasANameThatEveryPhoneTakes() {
        assertEquals("표지 2안", Words.fileName("표지 2안"))
        assertEquals("a b c", Words.fileName("a/b\\:*c"))
        assertEquals("Agent Chat", Words.fileName(" ..\n"))
        assertEquals(80, Words.fileName("가".repeat(300)).length)
    }

    @Test
    fun aLongReportBeginsWithWhatItAsks() {
        val report = "오늘 보고서예요.\n\n" + "주문이 늘었어요. ".repeat(20) + "\n\n내일도 보낼까요?"
        assertEquals("내일도 보낼까요?", Words.inShort(report, 60).split("\n").first())
        assertEquals("표지예요. 이대로 쓸까요?", Words.inShort("표지예요. 이대로 쓸까요?", 60))
        assertEquals(Words.plain("그냥 길어요. ".repeat(20)), Words.inShort("그냥 길어요. ".repeat(20), 60))
    }
}
