import { App, ItemView, Notice, Plugin, PluginSettingTab, SecretComponent, Setting, WorkspaceLeaf } from "obsidian";
import { BridgeClient, isActive, isHistorical, parseSettings, Settings, Status } from "./client";

const VIEW = "graphiti-bridge";

export default class GraphitiBridge extends Plugin {
  bridgeSettings!: Settings;

  async onload(): Promise<void> {
    this.bridgeSettings = parseSettings(await this.loadData());
    this.registerView(VIEW, leaf => new GraphitiView(leaf, this));
    this.addSettingTab(new GraphitiSettings(this.app, this));
    this.addRibbonIcon("network", "Open Graphiti Bridge", () => void this.openPanel());
    this.addCommand({ id: "open", name: "Open panel", callback: () => void this.openPanel() });
  }

  client(): BridgeClient {
    const token = this.app.secretStorage.getSecret(this.bridgeSettings.secretName);
    if (!token || !this.bridgeSettings.vaultId.trim()) throw new Error("Configure the bridge connection in Settings.");
    return new BridgeClient({ ...this.bridgeSettings }, token);
  }

  async update(patch: Partial<Settings>): Promise<void> {
    this.bridgeSettings = { ...this.bridgeSettings, ...patch };
    await this.saveData(this.bridgeSettings);
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW)) {
      if (leaf.view instanceof GraphitiView) leaf.view.reset();
    }
  }

  private async openPanel(): Promise<void> {
    try {
      const leaf = this.app.workspace.getLeavesOfType(VIEW)[0] ?? this.app.workspace.getRightLeaf(false);
      if (!leaf) throw new Error("Sidebar unavailable.");
      if (leaf.getViewState().type !== VIEW) await leaf.setViewState({ type: VIEW, active: true });
      await this.app.workspace.revealLeaf(leaf);
    } catch { new Notice("Could not open Graphiti Bridge."); }
  }

  onunload(): void {
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW)) {
      if (leaf.view instanceof GraphitiView) leaf.view.reset();
    }
    this.app.workspace.detachLeavesOfType(VIEW);
  }
}

class GraphitiSettings extends PluginSettingTab {
  constructor(app: App, private readonly bridge: GraphitiBridge) { super(app, bridge); }

  display(): void {
    const el = this.containerEl;
    el.empty();
    el.createEl("p", { text: "Graphiti Bridge · Rander Carrijo" });
    el.createEl("p", { text: "Connect to a separately installed local bridge. No provider account or provider credential is stored by this plugin." });
    new Setting(el).setName("Local bridge port").setDesc("Only 127.0.0.1 is supported in this build.")
      .addText(input => input.setValue(String(this.bridge.bridgeSettings.port)).onChange(async value => {
        const n = Number(value);
        if (/^\d+$/.test(value) && Number.isInteger(n) && n >= 1024 && n <= 65535) await this.bridge.update({ port: n });
      }));
    new Setting(el).setName("Vault identifier").setDesc("Use the identifier configured in the local service.")
      .addText(input => input.setValue(this.bridge.bridgeSettings.vaultId).onChange(async value =>
        this.bridge.update({ vaultId: value.trim() })));
    new Setting(el).setName("Bridge token").setDesc("Select a secret from Obsidian's secret storage.")
      .addComponent(parent => new SecretComponent(this.app, parent)
        .setValue(this.bridge.bridgeSettings.secretName).onChange(value => void this.bridge.update({ secretName: value ?? "" })));
    new Setting(el).setName("Test connection").addButton(button => button.setButtonText("Test").onClick(async () => {
      button.setDisabled(true);
      try {
        const status = await this.bridge.client().status();
        new Notice(status.capabilities.search ? "Bridge connected; search available." : "Bridge connected; search unavailable.");
      } catch (error) { new Notice(error instanceof Error ? error.message : "Connection failed."); }
      finally { button.setDisabled(false); }
    }));
  }
}

class GraphitiView extends ItemView {
  private controller?: AbortController;
  private connected?: Status;

  constructor(leaf: WorkspaceLeaf, private readonly bridge: GraphitiBridge) { super(leaf); }
  getViewType(): string { return VIEW; }
  getDisplayText(): string { return "Graphiti Bridge"; }
  getIcon(): string { return "network"; }

  reset(): void {
    this.controller?.abort();
    this.controller = undefined;
    this.connected = undefined;
    this.render();
  }

  async onOpen(): Promise<void> { this.render(); }
  async onClose(): Promise<void> { this.controller?.abort(); this.controller = undefined; this.connected = undefined; }

  private render(): void {
    const root = this.contentEl;
    root.empty();
    root.addClass("graphiti-bridge");
    root.createEl("h2", { text: "Graphiti Bridge" });
    const statusEl = root.createEl("p", { text: "Not connected", attr: { role: "status" } });
    const connect = root.createEl("button", { text: "Connect / refresh" });
    const workflowEl = root.createEl("p", { attr: { role: "status" } });
    workflowEl.hidden = true;
    const form = root.createEl("form", { cls: "gb-card" });
    const group = form.createEl("select", { attr: { "aria-label": "Project" } });
    const query = form.createEl("input", { attr: { type: "search", placeholder: "Search facts", "aria-label": "Search facts", maxlength: "500", required: "true" } });
    const history = form.createEl("label", { cls: "gb-actions" });
    const include = history.createEl("input", { attr: { type: "checkbox" } });
    history.appendText("Include historical and scheduled facts");
    const search = form.createEl("button", { text: "Search", attr: { type: "submit" }, cls: "mod-cta" });
    search.disabled = true;
    const list = root.createEl("ul", { cls: "gb-results" });
    root.createEl("small", { text: "Rander Carrijo · " + this.bridge.manifest.version });

    const begin = (): AbortController => {
      this.controller?.abort();
      const controller = new AbortController();
      this.controller = controller;
      return controller;
    };

    connect.onclick = async () => {
      const run = begin();
      this.connected = undefined;
      connect.disabled = true; search.disabled = true;
      group.empty(); list.empty(); statusEl.setText("Connecting...");
      workflowEl.hidden = true;
      try {
        const result = await this.bridge.client().status(run.signal);
        if (run.signal.aborted) return;
        this.connected = result;
        for (const id of result.groups) group.createEl("option", { text: id, value: id });
        statusEl.setText(result.capabilities.search ? "Connected · read-only" : "Connected · upstream unavailable");
        if (result.workflow !== undefined) {
          const health = result.workflow;
          workflowEl.setText(health
            ? `Graphiti: database ${health.database} · note projection ${health.projection} · raw watcher ${health.ingestion}`
            : "Graphiti workflow status unavailable for this vault.");
          workflowEl.hidden = false;
        }
        search.disabled = !result.capabilities.search || result.groups.length === 0;
      } catch (error) {
        if (!run.signal.aborted) statusEl.setText(error instanceof Error ? error.message : "Connection failed.");
      } finally { if (!run.signal.aborted) connect.disabled = false; }
    };

    group.onchange = () => {
      this.controller?.abort();
      list.empty();
      statusEl.setText("Project selected");
      search.disabled = !this.connected?.capabilities.search;
      connect.disabled = false;
    };

    form.onsubmit = async event => {
      event.preventDefault();
      const selected = group.value;
      if (!this.connected?.capabilities.search || !this.connected.groups.includes(selected) || !query.value.trim()) return;
      const run = begin();
      search.disabled = true; connect.disabled = true;
      list.empty(); statusEl.setText("Searching...");
      try {
        const facts = await this.bridge.client().search(selected, query.value.trim(), run.signal);
        if (run.signal.aborted || selected !== group.value) return;
        const visible = facts.filter(fact => include.checked || isActive(fact));
        for (const fact of visible) {
          const item = list.createEl("li");
          item.createEl("small", { text: isHistorical(fact) ? "Historical" : isActive(fact) ? "Active" : "Scheduled" });
          item.createEl("p", { text: fact.fact });
          item.createEl("small", { text: [fact.valid_at && "From " + fact.valid_at,
            fact.invalid_at && "Invalidated " + fact.invalid_at, fact.expired_at && "Expired " + fact.expired_at].filter(Boolean).join(" · ") });
        }
        statusEl.setText(visible.length + " matching facts");
      } catch (error) {
        if (!run.signal.aborted) statusEl.setText(error instanceof Error ? error.message : "Search failed.");
      } finally {
        if (!run.signal.aborted) { search.disabled = false; connect.disabled = false; }
      }
    };
  }
}
