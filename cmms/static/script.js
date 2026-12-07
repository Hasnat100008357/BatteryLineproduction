document.addEventListener("DOMContentLoaded", function () {
  var table = document.querySelector("#status-table tbody");
  if (!table) return;
  window.setInterval(function () {
    fetch("/api/maintenance-status", { headers: { Accept: "application/json" } })
      .then(function (response) { return response.ok ? response.json() : []; })
      .then(function (assets) {
        assets.forEach(function (asset) {
          var row = Array.prototype.find.call(table.rows, function (candidate) {
            return candidate.cells[0].textContent.indexOf(asset.asset_tag) !== -1;
          });
          if (!row) return;
          row.cells[3].innerHTML = asset.due_date + (asset.days_overdue ? "<small>" + asset.days_overdue + " days overdue</small>" : asset.days_until_due ? "<small>in " + asset.days_until_due + " days</small>" : "<small>Due today</small>");
          row.cells[4].innerHTML = '<span class="badge ' + asset.status.toLowerCase().replaceAll(" ", "-") + '">' + asset.status + "</span>";
        });
      })
      .catch(function () {});
  }, 60000);
});