"use strict";
const root = document.documentElement;
const guild = document.querySelector("#guild");
const theme = document.querySelector("#theme");
const refresh = document.querySelector("#refresh");
const main = document.querySelector("main");
const tabs = document.querySelectorAll("[data-tab]");
const labels = {
  ready:"Discord 接続", uptime:"稼働時間（秒）", bot_version:"Bot バージョン", maf_version:"MAF バージョン",
  cpu_percent:"プロセス CPU（%）", rss_bytes:"常駐メモリ（バイト）", db_bytes:"DB + WAL（バイト）",
  turns:"本日の送信成功", monthly_input_tokens:"今月の入力トークン", monthly_output_tokens:"今月の出力トークン", memories:"記憶件数",
  images:"保存画像数", image_bytes:"画像容量（バイト）", errors:"エラー件数",
  "models.chat":"対話モデル","models.embedding":"埋め込みモデル","models.memory_extraction":"抽出モデル",
  "models.summarization":"要約モデル","models.vision":"画像モデル","models.relevance":"関連度モデル",
  "models.web_search":"検索モデル","agent.temperature":"温度","agent.max_tokens":"共通出力上限",
  "output_limits.chat":"会話の出力上限","output_limits.web_search":"検索の出力上限","output_limits.vision":"画像解析の出力上限",
  "output_limits.memory_extraction":"記憶抽出の出力上限","output_limits.summarization":"要約の出力上限","output_limits.relevance":"関連性判定の出力上限",
  "conversation.channel_history_limit":"周辺履歴件数","conversation.short_term_limit":"短期履歴件数",
  "conversation.continuation.enabled":"会話継続","conversation.continuation.timeout_seconds":"継続時間（秒）",
  "conversation.continuation.max_turns":"継続上限（ターン）", "memory.idle_seconds":"抽出待機（秒）",
  "memory.batch_messages":"一括抽出件数","memory.retrieval_limit":"記憶検索件数",
  "memory.history_days":"履歴保存（日）","memory.image_days":"画像保存（日）",
  "tools.image_generation":"画像生成","agent.image_model":"画像生成モデル",
  "tools.web_search":"Web 検索","tools.url_reader":"URL 読み取り","tools.max_images":"画像上限（枚）",
  "tools.max_search_calls":"検索回数上限","tools.max_image_bytes":"画像上限（バイト）",
  system_prompt:"固定人格",x_mcp:"X MCP",
  channel:"チャンネル",display_name:"投稿者",user:"投稿",assistant:"応答",attachments:"添付件数",
  models:"使用モデル",input_tokens:"入力トークン",output_tokens:"出力トークン",response_ms:"応答時間（ms）",
  tools:"ツール",scope:"対象",level:"レベル",module:"モジュール",type:"例外型",
  http_status:"HTTP ステータス",error_code:"エラーコード",cause:"エラーメッセージ",
};
const stamp = time => new Date(time).toLocaleString("ja-JP",{timeZone:"Asia/Tokyo"})+" JST";
const node = (tag, text) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
};
function format(value) {
  if (Array.isArray(value)) return value.join("、") || "該当なし";
  if (typeof value === "boolean") return value ? "はい" : "いいえ";
  return value ?? "—";
}
const ragBar = document.querySelector("#rag-bar");
const ragFilter = document.querySelector("#rag-filter");
const ragLimit = document.querySelector("#rag-limit");
let ragSaving = false;
function renderRag(data) {
  const target = guild.value;
  const status = ragBar.querySelector("[role=status]");
  function show() {
    const query = ragFilter.value.trim().toLowerCase();
    const rows = data.channels.filter(row => (row.name+" "+row.id).toLowerCase().includes(query));
    const grid = node("section");
    grid.id = "rag-list";
    main.replaceChildren(grid);
    if (!rows.length) grid.append(node("p","該当するチャンネルがありません。"));
    for (const row of rows) {
      const card = node("div");
      const title = node("h2",row.name);
      const badge = node("strong",row.enabled ? "有効" : "無効");
      if (row.enabled) card.className = "enabled";
      card.append(badge,title,node("h3",row.id+" · 登録 "+row.count+"件"));
      card.append(node("p",row.shared ? "参照範囲　サーバー全体" : "参照範囲　この場所のみ"));
      if (!row.available) card.append(node("p","閲覧・履歴・送信権限やスレッドの状態を確認してください。"));
      if (row.busy) card.append(node("p","取り込み中です。更新して状態を確認してください。"));
      function button(action,label) {
        const btn = node("button",label);
        btn.disabled = ragSaving || (action !== "disable" && (!row.available || row.busy ||
          (action === "import" && ragLimit.value === "0")));
        btn.onclick = async () => {
          if (ragSaving || target !== guild.value) return;
          const limit = Number(ragLimit.value);
          const message = action === "disable"
            ? "雑談検索を停止して、この場所の検索データをすべて削除しますか？対話履歴と長期記憶は残ります。"
            : (limit ? "直近"+limit+"件を調べます。" : "新着だけを対象にします。")+(row.shared ? "同じサーバー内のどこからでも参照できます。" : "")+"チャンネルに通知して実行しますか？";
          if (!confirm(row.name+"（"+row.id+"）\n"+message)) return;
          ragSaving = true;
          grid.inert = true;
          ragLimit.disabled = ragFilter.disabled = true;
          status.textContent = row.name+" を変更中…";
          let result;
          try {
            const response = await fetch("/api/guilds/"+target+"/rag",{
              method:"POST",headers:{"Content-Type":"application/json","X-Monitor-Action":"rag"},
              body:JSON.stringify({channel:row.id,action,limit,revision:data.revision})
            });
            result = response.ok ? (await response.json()).data.message :
              response.status === 409 ? "状態が変わりました。最新の一覧を確認してください。" :
              "変更できませんでした。Botの権限と参加状況を確認してください。";
          } catch {
            result = "接続が切れました。更新して状態を確認してください。";
          } finally {
            ragSaving = false;
            ragLimit.disabled = ragFilter.disabled = false;
            if (tab === "rag") {
              status.textContent = guild.value === target ? row.name+" "+result : "";
              load();
            }
          }
        };
        card.append(btn);
      }
      if (row.enabled) {
        button("import","追加取り込み");
        button("disable","停止・削除");
      } else button("enable","有効にする");
      grid.append(card);
    }
  }
  ragFilter.oninput = ragLimit.onchange = show;
  show();
}

function render(data, tab) {
  main.replaceChildren();
  if (editBar) editBar.hidden = tab !== "parameters";
  if (tab === "rag") { ragBar.hidden = false; return renderRag(data); }
  if (tab === "errors") main.append(node("p","再起動時にエラー履歴は消去されます。"));
  if (Array.isArray(data) && !data.length) main.append(node("p","該当なし"));
  for (const row of Array.isArray(data) ? data : [data]) {
    const card = node("article");
    main.append(card);
    if (row.created_at != null) card.append(node("h2",stamp(row.created_at * 1000)));
    const grid = node("section");
    card.append(grid);
    for (const [key, item] of Object.entries(row)) {
      if (!Object.hasOwn(labels,key)) continue;
      const field = node("div");
      const title = node("h3",labels[key]);
      const value = tab === "parameters" ? item.value : item;
      if (tab === "parameters") title.append(node("small",item.source));
      if (["user","assistant","system_prompt"].includes(key)) field.className = "wide";
      field.append(title,node("p",format(value)));
      grid.append(field);
    }
    if (row.stack?.length) {
      const details = node("details");
      details.append(node("summary","詳細"));
      for (const frame of row.stack) details.append(node("p",frame.file+" · "+frame.function+" · "+frame.line+" 行"));
      card.append(details);
    }
  }
}

const registration = document.querySelector("#register");
const guildId = document.querySelector("#guild-id");
const statusLine = document.querySelector("#register-status");
let servers = [], syncing = false;
function checkGuild() {
  if (!registration || syncing) return;
  const selected = servers.find(g => g.id === guildId.value);
  registration.querySelector("button").disabled = !selected || selected.registered;
  statusLine.textContent = selected
    ? selected.name + (selected.registered ? " は登録済みです。" : " を同期先に追加できます。")
    : guildId.value ? "Botの参加を確認し、一覧を更新してください。" : "";
}
if (registration) {
  guildId.oninput = checkGuild;
  registration.onsubmit = async event => {
    event.preventDefault();
    const selected = servers.find(g => g.id === guildId.value);
    if (!selected || selected.registered || syncing) return;
    syncing = true;
    guildId.disabled = registration.querySelector("button").disabled = true;
    statusLine.textContent = selected.name + " と同期しています…";
    try {
      const response = await fetch("/api/guilds/"+selected.id+"/register", {
        method:"POST", headers:{"X-Monitor-Action":"register"}
      });
      if (!response.ok) {
        statusLine.textContent = ({
          403:"ownerでログインしてください。",
          404:"Botの参加を確認して一覧を更新してください。",
          502:"Discordとの同期に失敗しました。Botの参加状況と権限を確認してください。"
        })[response.status] || "登録を確認できません。更新して再度お試しください。";
        return;
      }
      const {data} = await response.json();
      selected.registered = true;
      const current = servers.find(g => g.id === selected.id);
      if (current) current.registered = true;
      for (const option of document.querySelector("#guild-options").options) {
        if (option.value === selected.id) option.label = selected.name + "（登録済み）";
      }
      statusLine.textContent = selected.name + (data.added ? " を追加して同期しました。" : " は登録済みです。");
      guild.value = selected.id;
      main.replaceChildren();
      load();
    } catch {
      statusLine.textContent = "接続を確認して一覧を更新してください。";
    } finally {
      syncing = guildId.disabled = false;
      registration.querySelector("button").disabled = selected.registered;
    }
  };
}

const editBar = document.querySelector("#edit-bar");
const editor = document.querySelector("#editor");
if (editor) {
  const form = document.querySelector("#settings");
  const fields = document.querySelector("#fields");
  const save = form.querySelector("[type=submit]");
  const cancel = document.querySelector("#cancel");
  const status = form.querySelector("[role=status]");
  const note = editBar.querySelector("span");
  const groups = {
    conversation:"会話", memory:"記憶と保存期間", tools:"検索と画像",
    x_mcp:"X 連携", models:"用途別モデル", output_limits:"出力上限（トークン）",
    agent:"生成設定", system_prompt:"固定人格"
  };
  let target, revision, changes, editRequest, saving = false;
  function addField(key, field) {
    const box = node("div");
    const label = node("label",labels[key]);
    label.htmlFor = "setting-"+key;
    const dropdown = ["model","boolean"].includes(field.type);
    const input = node(dropdown ? "select" : field.type === "text" ? "textarea" : "input");
    input.id = label.htmlFor;
    input.name = key;
    if (field.type === "model") {
      if (!field.choices.includes(field.value)) {
        const current = new Option(field.value+"（現在値・一覧外）",field.value);
        current.disabled = true;
        input.add(current);
      }
      for (const value of field.choices) input.add(new Option(value,value));
    } else if (field.type === "boolean") {
      input.add(new Option("有効","true"));
      input.add(new Option("無効","false"));
    } else if (field.type === "text") {
      input.maxLength = 4000;
      input.rows = 5;
      box.className = "wide";
    } else {
      input.type = "number";
      input.min = Math.min(field.value,field.min);
      input.max = Math.max(field.value,field.max);
      input.step = field.type === "integer" ? 1 : "any";
    }
    input.value = field.value;
    const initial = input.value;
    const reset = node("button","継承に戻す");
    reset.type = "button";
    reset.hidden = !field.overridden;
    const source = node("small",field.overridden ? "個別設定" : "継承中");
    label.append(source);
    function change() {
      const dirty = input.disabled || input.value !== initial;
      box.dataset.changed = String(dirty);
      if (input.disabled) changes[key] = null;
      else if (!dirty) delete changes[key];
      else if (field.type === "boolean") changes[key] = input.value === "true";
      else if (input.type === "number") changes[key] = input.valueAsNumber;
      else changes[key] = input.value;
      input.required = dirty;
      if (input.type === "number") {
        input.min = dirty ? field.min : Math.min(field.value,field.min);
        input.max = dirty ? field.max : Math.max(field.value,field.max);
      }
      source.textContent = input.disabled ? "継承予定" : dirty ? "変更あり" : field.overridden ? "個別設定" : "継承中";
      const count = Object.keys(changes).length;
      save.disabled = !count;
      status.textContent = count ? count+"項目を変更" : "";
    }
    input.oninput = change;
    reset.onclick = () => {
      input.disabled = !input.disabled;
      reset.textContent = input.disabled ? "元に戻す" : "継承に戻す";
      change();
    };
    box.append(label,input,reset);
    fields.append(box);
  }
  document.querySelector("#edit").onclick = async () => {
    editRequest = new AbortController();
    target = guild.value;
    changes = {};
    fields.replaceChildren();
    status.textContent = "読み込み中…";
    save.disabled = true;
    document.querySelector("#edit-title").textContent = guild.selectedOptions[0].text+" の設定";
    editor.showModal();
    editor.scrollTop = 0;
    try {
      const {data} = await get("/"+target+"/settings",editRequest.signal);
      revision = data.revision;
      status.textContent = "";
      for (const [prefix,title] of Object.entries(groups)) {
        const rows = Object.entries(data.fields).filter(([key]) => key.split(".")[0] === prefix);
        if (!rows.length) continue;
        fields.append(node("h3",title));
        if (prefix === "models") {
          fields.append(node("small",data.models_checked
            ? "OpenAIのモデル一覧と照合済みです。用途ごとの動作は未確認です。"
            : "OpenAIのモデル一覧を取得できないため、設定ファイルの候補を表示しています。"));
        }
        for (const [key,field] of rows) addField(key,field);
      }
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "設定を読み込めませんでした。";
    }
  };
  cancel.onclick = () => editor.close();
  editor.oncancel = event => { if (saving) event.preventDefault(); };
  editor.onclose = () => { editRequest.abort(); fields.replaceChildren(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (saving || !Object.keys(changes).length) return;
    if (["memory.history_days","memory.image_days"].some(k => k in changes) &&
        !confirm("保存期間を短くすると、期限を過ぎたデータは次回の整理で削除されます。保存しますか？")) return;
    saving = save.disabled = cancel.disabled = fields.inert = true;
    status.textContent = "保存中…";
    try {
      const response = await fetch("/api/guilds/"+target+"/settings", {
        method:"POST", headers:{"Content-Type":"application/json","X-Monitor-Action":"settings"},
        body:JSON.stringify({revision,changes})
      });
      if (!response.ok) {
        status.textContent = ({
          400:"入力値を確認してください。画像の保存日数は履歴の保存日数以下、会話の出力上限はモデルの入力枠内にしてください。",
          409:"設定が更新されました。閉じてから編集し直してください。",
          403:"設定の変更にはowner権限が必要です。"
        })[response.status] || "設定を保存できませんでした。";
        return;
      }
      editor.close();
      if (guild.value === target) note.textContent = "設定を保存しました。";
      load();
    } catch {
      status.textContent = "接続を確認して再読み込みしてください。";
    } finally {
      saving = save.disabled = cancel.disabled = fields.inert = false;
    }
  };
}

let tab = "overview", active, timer;
async function get(path,signal) {
  const response = await fetch("/api/guilds"+path,{signal,cache:"no-store"});
  if (!response.ok) throw Error();
  return response.json();
}
async function load(relist = false) {
  clearTimeout(timer);
  active?.abort();
  if (document.hidden) return;
  const controller = active = new AbortController();
  const signal = controller.signal;
  try {
    if (relist || !guild.value) {
      const {data} = await get("",signal);
      if (signal.aborted) return;
      const previous = guild.value;
      servers = data;
      if (registration) {
        document.querySelector("#guild-options").replaceChildren(...data.map(g =>
          new Option(g.name + (g.registered ? "（登録済み）" : ""), g.id)));
        checkGuild();
      }
      guild.replaceChildren(...data.map(g => new Option(g.name,g.id)));
      if (data.some(g => g.id === previous)) guild.value = previous;
      if (previous !== guild.value) main.replaceChildren();
      if (!guild.value) {
        main.textContent = "参加サーバーなし";
        refresh.textContent = "更新";
        return;
      }
    }
    const result = await get("/"+guild.value+"/"+tab,signal);
    if (signal.aborted) return;
    render(result.data,tab);
    document.querySelector("#last").textContent = "最終更新 " + stamp(result.as_of);
    refresh.textContent = "更新";
  } catch {
    if (signal.aborted) return;
    main.textContent = "取得できませんでした。接続を確認してください。";
    refresh.textContent = "再試行";
  } finally {
    if (!signal.aborted && tab !== "rag") timer = setTimeout(load, Number(root.dataset.interval)*1000);
  }
}
function switchView() {
  if (ragBar) {
    ragBar.hidden = true;
    ragBar.querySelector("[role=status]").textContent = "";
    ragFilter.value = "";
    ragFilter.oninput = ragLimit.onchange = null;
  }
  if (editBar) {
    editBar.hidden = true;
    editBar.querySelector("span").textContent = "";
  }
  main.replaceChildren();
  load();
}
tabs.forEach(button => button.onclick = () => {
  tab = button.dataset.tab;
  tabs.forEach(b => b.setAttribute("aria-pressed",String(b === button)));
  switchView();
});
guild.onchange = switchView;
refresh.onclick = () => load(true);
theme.value = root.dataset.theme = localStorage.getItem("theme") || root.dataset.theme;
theme.onchange = () => {
  root.dataset.theme = theme.value;
  localStorage.setItem("theme",theme.value);
};
document.addEventListener("visibilitychange",() => load(true));
load();
