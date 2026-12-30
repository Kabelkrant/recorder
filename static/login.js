"use strict";
document.querySelector("form").onsubmit = async event => {
  event.preventDefault();
  const alert = document.querySelector("[role=alert]");
  const field = document.getElementById("code");
  try {
    const res = await fetch("/api/login", {
      method: "POST", headers: {"Content-Type":"application/json", "X-Humax":"1"},
      body: JSON.stringify({code: field.value})
    });
    if (res.ok) location.replace("/");
    else alert.textContent = res.status === 401 ? "Controleer je toegangscode." : "Aanmelden geweigerd. Controleer het webadres.";
  } catch {
    alert.textContent = "Geen verbinding met de server.";
  }
};
