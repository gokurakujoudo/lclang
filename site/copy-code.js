document.querySelectorAll(".rst-content pre code").forEach((code) => {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "copy-code";
  button.textContent = "Copy";
  button.setAttribute("aria-label", "Copy code");
  const status = document.createElement("span");
  status.className = "copy-status";
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  code.addEventListener("copy", (event) => {
    // Some browsers drop the last newline when copying a selected block.
    const selection = window.getSelection();
    if (!event.clipboardData || selection?.rangeCount !== 1) return;
    const range = selection.getRangeAt(0);
    if (range.commonAncestorContainer === code && range.toString() === code.textContent) {
      event.clipboardData.setData("text/plain", code.textContent);
      event.preventDefault();
    }
  });
  let timer;
  button.addEventListener("click", async () => {
    clearTimeout(timer);
    status.textContent = "";
    try {
      await navigator.clipboard.writeText(code.textContent);
      status.textContent = "Code copied.";
    } catch {
      const selection = window.getSelection();
      if (selection) {
        const range = document.createRange();
        range.selectNodeContents(code);
        selection.removeAllRanges();
        selection.addRange(range);
      }
      status.textContent = selection && !selection.isCollapsed
        ? "Code selected. Copy manually."
        : "Select the code and copy it manually.";
    }
    timer = setTimeout(() => { status.textContent = ""; }, 5000);
  });
  code.parentElement.before(button);
  code.parentElement.after(status);
});
