package chat.agent.phone

/** What a message says in a notification. The page reads questions in the same way (text.js); both pass tests/support/questions.json. */
object Words {
    private val PATH = Regex("""`?(?<!\S)(~|/)\S*/\S+\.(png|jpe?g|webp|gif)`?(?=\s|\z)|`(~|/)[^`\n]+\.(png|jpe?g|webp|gif)`""", RegexOption.IGNORE_CASE)
    private val LINK = Regex("""!?\[([^\]]*)]\([^)\s]*\)""")
    private val BLOCKS = Regex("""```[\s\S]*?(```|\z)""")
    private val QUOTED = Regex("""(?m)```[\s\S]*?(?:```|\z)|~~~[\s\S]*?(?:~~~|\z)|`[^`\n]*`|^[ \t]*>[^\n]*""")
    val TO_OWNER = Regex("""^\s*@owner[,:]?(?:[ \t]*\n|[ \t]+)""", RegexOption.IGNORE_CASE)
    private val ASKS = Regex("""[?？](?![A-Za-z0-9_/=&%-])""")
    private val END = Regex("""[.!?…。？！]["'”’)\]]*(?=\s|\z)""")
    private val HEAD = Regex("""^#{1,6}\s+""")
    private val FENCE = Regex("""^\s*(`{3,}|~{3,})[^`]*$""")
    private val RULE = Regex("""^\s*([-*_])(\s*\1){2,}\s*$""")
    private val DIVIDER = Regex("""^\s*\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?\s*)?$""")
    // Not a date, which Korean writes "12. 24.".
    private val ITEM = Regex("""^(\s*)([-*+]|(?!\d+\.\s+\d{1,2}\.(?:\s|$))\d{1,3}[.)])\s+(.*)$""")

    /** Without its marks, but with its lines. A picture stands beside it, so its path goes. */
    fun plain(text: String): String {
        fun read(text: String) = text.split("\n").filter { !DIVIDER.matches(it) && !RULE.matches(it) }.joinToString("\n") { line ->
            // The cells of a table.
            if (Regex("""^\s*\|.*\|\s*$""").matches(line)) line.split("|").map(String::trim).filter(String::isNotEmpty).joinToString(" · ")
            else line.replace(HEAD, "").replace(Regex("""^\s*>\s?"""), "").replace(Regex("""^\s*[-*+]\s+(\[[ xX]]\s+)?"""), "• ")
        }.replace(LINK, "$1").replace(Regex("""\*\*|~~|`+"""), "").replace(Regex("""(?<![\w*])\*(\S([^*\n]*\S)?)\*(?![\w*])"""), "$1").replace(Regex("""\n\s*\n"""), "\n").trim()
        val own = text.replace(TO_OWNER, "").replace(PATH, "")
        return read(own.replace(BLOCKS, " ")).ifEmpty { read(own) }
    }

    /** What a picture is called outside this app, without what no file may have in its name. */
    fun fileName(said: String) = said.replace(Regex("""[/\\:*?"<>|\p{Cntrl}]+"""), " ").trim(' ', '.').take(80).trim().ifEmpty { "Agent Chat" }

    /** With what it asks first, where only its beginning shows. */
    fun inShort(text: String, room: Int): String {
        val (before, asked, after) = question(text)
        return if (asked.isEmpty() || plain(text).length <= room) plain(text) else listOf(asked, before, after).map(::plain).filter(String::isNotEmpty).joinToString("\n")
    }

    /** The question in a text, with what stands before and after it: its last sentence that asks, or the whole list that asks. */
    fun question(text: String): Triple<String, String, String> {
        val none = Triple("", "", text)
        val quoted = QUOTED.findAll(text).map { it.range }.toList()
        val end = 1 + (ASKS.findAll(text).map { it.range.first }.lastOrNull { at -> quoted.none { at in it } } ?: return none)
        val line = text.lastIndexOf('\n', end - 2) + 1
        val lines = text.split("\n")
        val at = text.take(line).count { it == '\n' }
        fun isItem(line: String) = ITEM.matches(line) || line.isEmpty() || line[0].isWhitespace()
        if (ITEM.matches(lines[at])) {
            var first = at
            var last = at
            while (first > 0 && isItem(lines[first - 1])) first--
            while (last < lines.size - 1 && isItem(lines[last + 1])) last++
            fun part(from: Int, to: Int) = lines.subList(from, to).joinToString("\n").trimStart('\n').trimEnd()
            return Triple(part(0, first), part(first, last + 1), part(last + 1, lines.size))
        }
        val from = END.findAll(text, line).map { it.range.last + 1 }.takeWhile { it < end }.lastOrNull() ?: line
        val asked = text.substring(from, end).replace(TO_OWNER, "").trim()
        val isPlain = '|' !in lines[at] && listOf(FENCE, RULE).none { it.matches(lines[at]) } && !HEAD.containsMatchIn(lines[at]) && !lines[at].trimStart().startsWith(">")
        // Whether the marks in it are complete, so that it can stand alone.
        val isWhole = listOf("**", "`", "__", "~~").all { asked.split(it).size % 2 == 1 } && asked.count { it == '[' } == asked.count { it == ']' }
        return if (isPlain && isWhole) Triple(text.take(from).trim(), asked, text.drop(end).trim()) else none
    }
}
