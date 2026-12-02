// The analysis takes a while. This only disables the button and says so; without JavaScript
// the form still works, it just gives no sign that anything is happening.
document.querySelectorAll("form.analyze-form").forEach(function (form) {
  var button = form.querySelector("button");
  var label = button.textContent;
  form.addEventListener("submit", function () {
    button.disabled = true;
    button.textContent = "מנתח…";
  });
  // Back from the bfcache shows the page as it was left: put the button back
  window.addEventListener("pageshow", function () {
    button.disabled = false;
    button.textContent = label;
  });
});
