"use strict";

const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const crypto = require("node:crypto");
const Module = require("node:module");

process.env.KDX_WRAPPER_TEST = "1";

const registeredCommands = new Map();
const configurationUpdates = [];
const appServerWrites = [];
let lastSpawnOptions;
let upstreamActivated = false;
let showCurrentProjectSessionsOnly = true;

function configuration(section) {
  return {
    get(key, defaultValue) {
      if (section === "kdx" && key === "cliExecutable") {
        return process.execPath;
      }
      if (section === "kdx" && key === "updateChecks") {
        return false;
      }
      if (section === "kdx" && key === "showCurrentProjectSessionsOnly") {
        return showCurrentProjectSessionsOnly;
      }
      return defaultValue;
    },
    inspect(key) {
      if (section === "chatgpt" && key === "localeOverride") {
        return { globalValue: "zh-CN" };
      }
      if (
        section === "chatgpt" &&
        key === "runCodexInWindowsSubsystemForLinux"
      ) {
        return { globalValue: true };
      }
      return {};
    },
    async update(key, value, target) {
      configurationUpdates.push({ key, section, target, value });
    },
  };
}

const vscode = {
  ConfigurationTarget: { Global: 1 },
  ProgressLocation: { Notification: 15 },
  commands: {
    registerCommand(command, callback) {
      registeredCommands.set(command, callback);
      return { dispose() {} };
    },
    async executeCommand() {},
  },
  env: { async openExternal() {} },
  Uri: {
    file(value) {
      return { fsPath: value };
    },
    parse(value) {
      return { value };
    },
  },
  window: {
    async showErrorMessage() {},
    async showInformationMessage() {},
    async showWarningMessage() {},
    async withProgress(_options, task) {
      return task();
    },
  },
  workspace: {
    workspaceFolders: [
      { uri: { fsPath: "/workspace/one" } },
      { uri: { fsPath: "/workspace/two" } },
    ],
    getConfiguration(section) {
      return configuration(section);
    },
  },
};

const upstream = {
  async activate() {
    upstreamActivated = true;
    const appServer = childProcess.spawn(process.execPath, ["app-server"], {
      env: {
        CODEX_INTERNAL_ORIGINATOR_OVERRIDE: "codex_vscode",
        CODEX_HOME: "/should-not-override",
        KDX_HOME: "/custom",
      },
    });
    appServer.stdin.write(
      `${JSON.stringify({ id: 1, method: "thread/list", params: { limit: 50 } })}\n`,
    );
    appServer.stdin.write(
      `${JSON.stringify({ id: 2, method: "thread/read", params: { threadId: "t1" } })}\n`,
    );
    appServer.stdin.write(
      `${JSON.stringify({ id: 3, method: "thread/list", params: { cwd: "/explicit" } })}\n`,
    );
    appServer.stdin.write('{"id":4,"method":"thread/');
    appServer.stdin.write('list","params":{"cwd":null}}\n');
    const output = childProcess.execFileSync(
      "/missing/extension/bin/macos-aarch64/kdx",
      ["--version"],
      {
        encoding: "utf8",
      },
    );
    assert.match(output, /^v?\d+\.\d+\.\d+/);
    return "activated";
  },
  async deactivate() {
    return "deactivated";
  },
};

childProcess.spawn = function spawn(command, args, options) {
  assert.equal(command, process.execPath);
  assert.deepEqual(args, ["app-server"]);
  lastSpawnOptions = options;
  return {
    stdin: {
      write(chunk) {
        appServerWrites.push(chunk);
        return true;
      },
    },
  };
};

const originalLoad = Module._load;
Module._load = function load(request, parent, isMain) {
  if (request === "vscode") {
    return vscode;
  }
  if (request === "./extension-upstream.js") {
    return upstream;
  }
  return originalLoad.call(this, request, parent, isMain);
};

async function main() {
  const disposables = [];
  const context = {
    extension: { packageJSON: { version: "1.2.3" } },
    globalState: {
      get(_key, defaultValue) {
        return defaultValue;
      },
      async update() {},
    },
    subscriptions: {
      push(disposable) {
        disposables.push(disposable);
      },
    },
  };
  const wrapper = require("./extension-wrapper.js");
  assert.equal(
    wrapper.__test.isVsixUpdate(
      { build: "aaaaaaaaaaaa", version: "1.2.3" },
      { kdxBuild: "aaaaaaaaaaaa", version: "1.2.3" },
    ),
    false,
  );
  assert.equal(
    wrapper.__test.isVsixUpdate(
      { build: "bbbbbbbbbbbb", version: "1.2.3" },
      { kdxBuild: "aaaaaaaaaaaa", version: "1.2.3" },
    ),
    true,
  );
  assert.equal(
    wrapper.__test.isVsixUpdate(
      { build: "aaaaaaaaaaaa", version: "1.2.4" },
      { kdxBuild: "aaaaaaaaaaaa", version: "1.2.3" },
    ),
    true,
  );
  assert.equal(
    wrapper.__test.isVsixUpdate(
      { build: "bbbbbbbbbbbb", version: "1.2.2" },
      { kdxBuild: "aaaaaaaaaaaa", version: "1.2.3" },
    ),
    false,
  );
  const selectedAsset = wrapper.__test.selectVsixAsset(
    {
      assets: [
        { name: "kdx-1.2.3-aaaaaaaaaaaa-darwin-arm64.vsix" },
        { name: "kdx-1.2.3-bbbbbbbbbbbb-darwin-arm64.vsix" },
      ],
      vsix_build: "bbbbbbbbbbbb",
      vsix_version: "1.2.3",
    },
    "darwin-arm64",
  );
  assert.equal(selectedAsset.build, "bbbbbbbbbbbb");
  const linuxFallbackAsset = wrapper.__test.selectVsixAsset(
    {
      assets: [
        { name: "kdx-1.2.3-aaaaaaaaaaaa-darwin-arm64.vsix" },
        { name: "kdx-1.2.3-bbbbbbbbbbbb-darwin-arm64.vsix" },
      ],
      vsix_build: "bbbbbbbbbbbb",
      vsix_version: "1.2.3",
    },
    "linux-x64",
  );
  assert.equal(
    linuxFallbackAsset.name,
    "kdx-1.2.3-bbbbbbbbbbbb-darwin-arm64.vsix",
  );
  const universalAsset = wrapper.__test.selectVsixAsset(
    {
      assets: [
        { name: "kdx-1.2.3-bbbbbbbbbbbb-darwin-arm64.vsix" },
        { name: "kdx-1.2.3-bbbbbbbbbbbb.vsix" },
      ],
      vsix_build: "bbbbbbbbbbbb",
      vsix_version: "1.2.3",
    },
    "linux-x64",
  );
  assert.equal(universalAsset.name, "kdx-1.2.3-bbbbbbbbbbbb.vsix");
  assert.equal(
    wrapper.__test.selectVsixAsset(
      {
        assets: [{ name: "kdx-1.2.3-aaaaaaaaaaaa-darwin-arm64.vsix" }],
        vsix_build: "bbbbbbbbbbbb",
        vsix_version: "1.2.3",
      },
      "darwin-arm64",
    ),
    undefined,
  );
  assert.deepEqual(wrapper.__test.currentProjectSessionCwds(), [
    "/workspace/one",
    "/workspace/two",
  ]);
  assert.equal(
    wrapper.__test.rewriteThreadListRequests(
      '{"id":1,"method":"thread/list","params":{}}\n',
      "/workspace/one",
    ),
    '{"id":1,"method":"thread/list","params":{"cwd":"/workspace/one"}}\n',
  );
  assert.equal(
    wrapper.__test.rewriteThreadListRequests(
      '{"id":1,"method":"thread/list","params":{"cwd":"/explicit"}}\n',
      "/workspace/one",
    ),
    '{"id":1,"method":"thread/list","params":{"cwd":"/explicit"}}\n',
  );
  assert.equal(
    wrapper.__test
      .rewriteThreadListRequests(
        Buffer.from('{"id":1,"method":"thread/list","params":{}}\n'),
        ["/workspace/one", "/workspace/two"],
      )
      .toString("utf8"),
    '{"id":1,"method":"thread/list","params":{"cwd":["/workspace/one","/workspace/two"]}}\n',
  );
  assert.equal(
    wrapper.__test.rewriteThreadListRequests(
      '{"id":1,"method":"thread/list"}\n',
      "/workspace/one",
    ),
    '{"id":1,"method":"thread/list","params":{"cwd":"/workspace/one"}}\n',
  );
  assert.equal(
    wrapper.__test.rewriteThreadListRequests(
      '{"id":1,"method":"thread/list","params":{"cwd":null}}\n',
      "/workspace/one",
    ),
    '{"id":1,"method":"thread/list","params":{"cwd":"/workspace/one"}}\n',
  );
  assert.equal(
    wrapper.__test.rewriteThreadListRequests("partial json", "/workspace/one"),
    "partial json",
  );
  showCurrentProjectSessionsOnly = false;
  assert.equal(wrapper.__test.currentProjectSessionCwds(), undefined);
  showCurrentProjectSessionsOnly = true;
  const installer = Buffer.from("verified KDX installer");
  const installerChecksum = Buffer.from(
    `${crypto.createHash("sha256").update(installer).digest("hex")}  install.sh\n`,
  );
  const selectedInstaller = wrapper.__test.selectCliInstaller({
    assets: [
      {
        browser_download_url: "https://example.test/install.sh",
        name: "install.sh",
      },
      {
        browser_download_url: "https://example.test/install.sh.sha256",
        name: "install.sh.sha256",
      },
    ],
  });
  assert.equal(selectedInstaller.installer.name, "install.sh");
  assert.equal(selectedInstaller.checksum.name, "install.sh.sha256");
  assert.equal(
    wrapper.__test.verifiedDownload(installer, installerChecksum, "install.sh"),
    installer,
  );
  assert.throws(
    () =>
      wrapper.__test.verifiedDownload(
        Buffer.from("tampered installer"),
        installerChecksum,
        "install.sh",
      ),
    /SHA-256 verification failed/,
  );
  assert.equal(
    wrapper.__test.selectCliInstaller({
      assets: [{ name: "install.sh" }, { name: "install.sh.sha256" }],
    }),
    undefined,
  );
  const mirrored = wrapper.__test.mirrorCodexEnv({
    env: {
      CODEX_INTERNAL_ORIGINATOR_OVERRIDE: "codex_vscode",
      CODEX_HOME: "/legacy",
      KDX_HOME: "/explicit",
    },
  });
  assert.equal(mirrored.env.KDX_INTERNAL_ORIGINATOR_OVERRIDE, "codex_vscode");
  assert.equal(mirrored.env.KDX_HOME, "/explicit");
  assert.equal(
    await wrapper.__test.offerVsixUpdate(
      {
        extension: { packageJSON: { kdxBuild: "aaaaaaaaaaaa", version: "1.2.3" } },
        globalState: {
          get(key, defaultValue) {
            return key === "kdx.pendingInstalledVsix"
              ? "1.2.4-bbbbbbbbbbbb"
              : defaultValue;
          },
          async update() {},
        },
      },
      {
        assets: [{ name: "kdx-1.2.4-bbbbbbbbbbbb-darwin-arm64.vsix" }],
        vsix_build: "bbbbbbbbbbbb",
        vsix_version: "1.2.4",
      },
      false,
    ),
    true,
  );
  assert.equal(await wrapper.activate(context), "activated");
  assert.equal(upstreamActivated, true);
  assert.equal(
    lastSpawnOptions.env.KDX_INTERNAL_ORIGINATOR_OVERRIDE,
    "codex_vscode",
  );
  assert.equal(lastSpawnOptions.env.KDX_HOME, "/custom");
  assert.deepEqual(
    appServerWrites.map((line) => JSON.parse(line)),
    [
      {
        id: 1,
        method: "thread/list",
        params: { cwd: ["/workspace/one", "/workspace/two"], limit: 50 },
      },
      { id: 2, method: "thread/read", params: { threadId: "t1" } },
      { id: 3, method: "thread/list", params: { cwd: "/explicit" } },
      {
        id: 4,
        method: "thread/list",
        params: { cwd: ["/workspace/one", "/workspace/two"] },
      },
    ],
  );
  assert.equal(registeredCommands.has("kdx.checkForUpdates"), true);
  assert.deepEqual(configurationUpdates, [
    { key: "localeOverride", section: "kdx", target: 1, value: "zh-CN" },
    {
      key: "runKDXInWindowsSubsystemForLinux",
      section: "kdx",
      target: 1,
      value: true,
    },
  ]);
  assert.equal(await wrapper.deactivate(), "deactivated");
  for (const disposable of disposables) {
    disposable.dispose();
  }
  console.log("KDX VS Code wrapper tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
