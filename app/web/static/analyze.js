// The analysis takes a while. This only disables the button, says so and announces it to a screen
// reader; without JavaScript the form still works, it just gives no sign that anything is happening.
document.querySelectorAll("form.analyze-form").forEach(function (form) {
  var button = form.querySelector("button");
  var status = form.querySelector("#analyze-status");
  var label = button.textContent;
  form.addEventListener("submit", function () {
    button.disabled = true;
    button.textContent = "מנתח…";
    status.textContent = "הניתוח מתבצע, אנא המתינו.";
  });
  // Back from the bfcache shows the page as it was left: put the button back
  window.addEventListener("pageshow", function () {
    button.disabled = false;
    button.textContent = label;
    status.textContent = "";
  });
});
