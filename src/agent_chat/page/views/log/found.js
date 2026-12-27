// The words that were found in a message.


// The words that were looked for: what hides them unfolds, and they are selected.
let found = null;
export function showWords(node, marks) {
  for (const mark of marks) {
    const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      const text = texts.currentNode, body = text.parentElement.closest(".body, .said"), at = body ? text.data.search(mark) : -1;
      if (at < 0) continue;
      if (body.classList.contains("folded")) body.nextElementSibling.click();
      const range = document.createRange(), to = at + text.data.match(mark)[0].length;
      range.setStart(text, at);
      range.setEnd(text, to);
      getSelection().setBaseAndExtent(text, at, text, to);
      return (found = range);
    }
  }
  return null;
}
// Whether it is those that are marked, and nothing that the owner has marked.
export function areFound() {
  const now = getSelection();
  return Boolean(found) && now.anchorNode === found.startContainer && now.focusNode === found.endContainer && now.anchorOffset === found.startOffset && now.focusOffset === found.endOffset;
}
