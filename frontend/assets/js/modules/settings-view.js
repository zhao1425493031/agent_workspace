/* global window */
(function (global) {
  global.AWSettings = {
    async loadAlertSettings(api) {
      try {
        return await api("/api/ops/alert-settings");
      } catch (_) {
        return null;
      }
    },
    async checkAlerts(api) {
      return api("/api/ops/check-alerts", { method: "POST" });
    }
  };
})(window);
