document.addEventListener("DOMContentLoaded", function () {
  if (!window.alertify) return;
  alertify.defaults.transition = "zoom";
  alertify.defaults.theme.ok = "btn btn-danger";
  alertify.defaults.theme.cancel = "btn btn-outline-secondary";
  alertify.defaults.glossary.ok = "Sí, salir";
  alertify.defaults.glossary.cancel = "Cancelar";

  const logoutBtn = document.getElementById("logout-btn");
  if (!logoutBtn) return;

  logoutBtn.addEventListener("click", function (e) {
    e.preventDefault();
    const href = this.getAttribute("href");
    alertify
      .confirm(
        `<div class="d-flex align-items-start gap-3">
          <div>
            <h6 class="mb-1">Cerrar sesión</h6>
            <p class="mb-0 text-muted small">Estás a punto de salir de tu cuenta. ¿Deseas continuar?</p>
          </div>
        </div>`,
        function(){ window.location.href = href; },
        function(){}
      )
      .set("title","Confirmación")
      .set("reverseButtons", true);
  });
});
