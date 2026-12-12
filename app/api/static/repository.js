import { $, state, pretty, api } from "./core.js";

export function createRepository(dependencies) {
  const { fillTable, setText, showTab } = dependencies;

    async function refreshOverview() {
      const data = await api("/api/overview");
      setText("ov-total", data.total);
      setText("ov-verified", data.verified);
      setText("ov-unverified", data.unverified);
      setText("ov-problems", data.corrupted_or_incomplete);
      setText("ov-duplicates", data.duplicate_packages);
      setText("ov-recent-count", (data.recent || []).length);
      fillTable($("#ov-manufacturers"), Object.entries(data.by_manufacturer || {}).map(([key, value]) => [key, value]));
      fillTable($("#ov-assessments"), Object.entries(data.assessments || {}).map(([key, value]) => [key, value]));
      fillTable($("#ov-recent"), (data.recent || []).map((row) => [
        row.imported_at, row.manufacturer, row.exact_model, row.package_format, row.archive_status,
      ]));
    }

    async function refreshRepository() {
      const params = new URLSearchParams();
      const search = $("#repo-search").value.trim();
      const manufacturer = $("#repo-manufacturer").value;
      const android = $("#repo-android").value;
      const region = $("#repo-region").value;
      const format = $("#repo-format").value;
      if (search) params.set("search", search);
      if (manufacturer) params.set("manufacturer", manufacturer);
      if (android) params.set("android_version", android);
      if (region) params.set("region", region);
      if (format) params.set("package_format", format);
      state.rows = await api(`/api/firmware?${params.toString()}`);
      fillTable($("#repo-table"), state.rows.map((row) => [
        row.id, row.manufacturer, row.exact_model, row.codename, row.chipset_model,
        row.android_version, row.build_number, row.region, row.package_format,
        Number(row.file_size || 0).toLocaleString(), row.archive_status, row.sha256,
      ]));

      const androidValues = [...new Set(state.rows.map((row) => row.android_version).filter(Boolean))].sort();
      const regionValues = [...new Set(state.rows.map((row) => row.region).filter(Boolean))].sort();
      for (const [selector, values] of [["#repo-android", androidValues], ["#repo-region", regionValues]]) {
        const select = $(selector);
        const current = select.value;
        select.replaceChildren(new Option(selector.includes("android") ? "All Android versions" : "All regions", ""));
        values.forEach((value) => select.appendChild(new Option(value, value)));
        select.value = values.includes(current) ? current : "";
      }
    }

    async function inspectPackage(id) {
      const data = await api(`/api/firmware/${id}`);
      $("#inspector-title").textContent = `Record #${data.id} — ${data.filename}`;
      $("#inspector-metadata").textContent = pretty(data.metadata);
      $("#inspector-integrity").textContent = pretty(data.integrity);
      $("#inspector-verification").textContent = pretty(data.verification);
      $("#inspector-compatibility").textContent = data.compatibility ? pretty(data.compatibility) : "Not assessed.";
      fillTable($("#inspector-contents"), [...(data.contents || []), ...(data.partitions || [])].map((entry) => [entry]));
      showTab("inspector");
    }

    async function refreshAll() {
      await refreshOverview();
      await refreshRepository();
    }


  return {
    refreshOverview,
    refreshRepository,
    inspectPackage,
    refreshAll,
  };
}
