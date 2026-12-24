/* The message boxes on a phone: one line until you tap it. "+" and send stay where they are, so a tap never misses them.
   Open means the class "open": it stays while you use anything in the box, and goes when you send or tap elsewhere. */
"use strict";
(() => {
  for (const [boxId, fieldId, sendId] of [["roomComposer", "roomPrompt", "roomSend"], ["mainComposer", "prompt", "send"]]) {
    const box = document.getElementById(boxId), field = document.getElementById(fieldId);
    for (const event of ["focus", "click", "input"]) field.addEventListener(event, () => box.classList.add("open"));
    // Sent: the conversation gets the screen back. Enter that makes a new line is an input, which opens it again.
    field.addEventListener("keydown", event => { if (event.key === "Enter" && !event.isComposing) box.classList.remove("open"); });
    document.getElementById(sendId).addEventListener("click", () => box.classList.remove("open"));
    document.addEventListener("pointerdown", event => {
      if (!box.contains(event.target) && !event.target.closest("dialog, [role=menu]")) box.classList.remove("open");
    });
    document.addEventListener("focusin", event => {
      if (!box.contains(event.target) && !event.target.closest("dialog, [role=menu]")) box.classList.remove("open");
    });
  }
  /* The Room has no second line at the top on a phone, so its menu adds people. */
  document.getElementById("roomMenuSettings").before(ui.el("button", {id: "roomMenuPerson", role: "menuitem", type: "button",
    "data-for": "room", "data-writer-only": "", icon: "plus", onclick: () => people.person()}, "Add person"));
})();
