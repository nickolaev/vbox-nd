"use strict";
const $ = id => document.getElementById(id);
const messages = {
  401: "Incorrect admin password. Try again.",
  422: "Choose a different password of 12–128 bytes without control characters.",
  429: "Too many attempts. Wait a minute before trying again."
};

$("login").addEventListener("submit", async event => {
  event.preventDefault();
  if ($("submit").disabled) return;
  const body = {password: $("password").value};
  const error = $("login-error");
  error.textContent = "";
  if (!$("change").hidden) {
    body.new_password = $("new-password").value;
    if (!body.new_password || body.new_password !== $("confirmation").value) {
      error.textContent = "Enter the same new password twice.";
      return;
    }
  }
  $("submit").disabled = true;
  try {
    const response = await fetch("/api/login", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
    });
    if (response.ok) {
      location.replace("/");
    } else if (response.status === 409) {
      $("heading").textContent = "Change your password";
      $("change").hidden = false;
      $("submit").textContent = "Change password and sign in";
      $("new-password").focus();
    } else {
      error.textContent = messages[response.status] || "Sign-in failed. Try again.";
      if (response.status === 401) {
        $("change").hidden = true;
        $("heading").textContent = $("submit").textContent = "Sign in";
        $("password").value = $("new-password").value = $("confirmation").value = "";
        $("password").focus();
      }
    }
  } catch {
    error.textContent = "Cannot reach the gateway. Check your connection.";
  } finally {
    $("submit").disabled = false;
  }
});
