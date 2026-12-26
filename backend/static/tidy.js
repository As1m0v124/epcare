/* 只请求离线接口。所有录入内容都用 textContent 显示。 */
window.tidyPanel = (() => {
  const status = $('#tidyStatus');
  const run = $('#tidyRun fieldset');
  const editor = $('#tidyZones fieldset');
  const profile = $('#tidyProfile');
  const scenario = $('#tidyCase');
  const saveFile = $('#tidyExport');
  const activeButton = $('#tidyActive');
  const activeHomes = () => ['家庭甲', '家庭乙'].map(name =>
    setup.profiles.find(p => !p.preset && p.household === name));
  const zones = ['A', 'B'];
  let setup, results = [], epoch = 0, dirty = false;

  function node(tag, text, cls) {
    const n = document.createElement(tag);
    n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }

  function displayMap() {
    $('#tidyMap').replaceChildren(...zones.map(id => {
      const z = setup.zones[id];
      const selected = results.filter(r => r.decision.zone === id).map(r => r.decision.household);
      const box = node('div', '', 'subpanel ' + (!z.enabled ? 'off' : selected.length ? 'target' : ''));
      const desc = node('span', z.name);
      desc.append(node('small', 'ID ' + setup.tags[id] + ' · ' +
        (selected.length ? selected.join('、') + ' 目标区' : z.enabled ? '可用' : '暂停使用')));
      box.append(node('b', id), desc);
      return box;
    }));
  }

  function clear(message) {
    results = [];
    saveFile.disabled = true;
    $('#tidyTrace').replaceChildren();
    status.textContent = message;
    if (setup) displayMap();
  }

  function busy(value) {
    run.disabled = value || !setup || dirty;
    editor.disabled = value || !setup?.editable;
    $('#tidyRefresh').disabled = value;
  }

  function explain(err) {
    try {
      const detail = JSON.parse(err.message).detail;
      if (typeof detail === 'string') return detail;
    } catch (_) {}
    return '请求失败，请检查登录状态与联调服务。';
  }

  async function refresh(discard = false) {
    if (dirty && !discard) return;
    const id = ++epoch;
    const current = profile.value;
    dirty = false;
    setup = undefined;
    $('#tidyMap').replaceChildren();
    clear('正在读取双区设置…');
    busy(true);
    try {
      const data = await api('/api/tidy/setup');
      if (id !== epoch) return;
      setup = data;
      activeButton.hidden = !activeHomes().every(Boolean);
      if (!current && setup.local_qwen && !activeButton.hidden) {
        $('#tidyInfer').checked = true;
      }
      profile.replaceChildren(...data.profiles.map(p => new Option(
        p.household + (p.preset ? ' · 预设' : ' · 当前') + ' v' + p.version,
        JSON.stringify([p.preset, p.household]))));
      if ([...profile.options].some(o => o.value === current)) profile.value = current;
      else if (setup.local_qwen && !activeButton.hidden) profile.value = JSON.stringify([false, '家庭甲']);
      scenario.replaceChildren(...Object.entries(data.cases).map(([k, v]) => new Option(v, k)));
      for (const key of zones) {
        $('#tidyName' + key).value = data.zones[key].name;
        $('#tidyEnabled' + key).checked = data.zones[key].enabled;
      }
      clear((setup.local_qwen ? '生效规则由本机 Qwen 从家庭示例归纳。预设对照单独统计。' :
        '预设用于规则对照。小黑纸盒的去向仅作演示。') +
        (setup.editable ? '' : ' 当前账号仅可查看区域设置。'));
    } catch (e) {
      if (id === epoch) clear(explain(e));
    } finally {
      if (id === epoch) busy(false);
    }
  }

  function trace(r) {
    const d = r.decision;
    const source = { mapping: '精确映射', model: '模型推断', manual: '人工复核' }[d.source];
    const box = node('div', '', 'subpanel');
    const head = node('div', '', 'row between row-tight');
    head.append(node('strong', d.household + ' v' + d.version + ' · ' + d.item +
      (d.zone ? ' → ' + d.zone + ' 区' : ' · 未选区')));
    const ok = r.outcome === 'completed';
    head.append(node('span', ok ? '回放完成' : '中止待核', 'chip ' + (ok ? 'ok' : 'warn')));
    const steps = node('ol', '');
    r.steps.forEach((s, i) => {
      const li = node('li', (i + 1) + ' ' + s.stage, s.ok ? 'pass' : 'pause');
      li.title = s.detail;
      steps.append(li);
    });
    const ledger = {unchanged: '账本未改', placed: '已记录模拟落点', needs_review: '位置待核'};
    box.append(head, node('div', [source, d.model, ledger[r.ledger.status]].filter(Boolean).join(' · '), 'small'));
    if (!d.preset && r.summary) {
      box.append(node('div', [d.summary_model, r.summary].filter(Boolean).join(' · '), 'tidy-rule'));
    }
    if (d.reference_item) {
      box.append(node('div', '匹配示例「' + d.reference_item + '」 · ' +
        (d.summary_verified ? '归纳规则与示例一致' : '请核对归纳规则'), 'small'));
    }
    box.append(steps, node('div', r.steps.at(-1).detail, 'small'));
    return box;
  }

  async function simulate(compare) {
    if (run.disabled || !$('#tidyRun').reportValidity()) return;
    const item = $('#tidyItem').value.trim();
    if (!item) return clear('请填写物品名。');
    const id = ++epoch;
    const list = compare === 'active' ? activeHomes() : compare === 'preset'
      ? setup.profiles.filter(p => p.preset) : [setup.profiles[profile.selectedIndex]];
    const args = {item, infer: $('#tidyInfer').checked, revision: setup.revision, scenario: scenario.value};
    busy(true);
    clear(compare === 'active' ? '正在核对两户生效规则…' : '正在回放…');
    try {
      const next = [];
      for (const p of list) {
        const {household, version, preset} = p;
        next.push(await api('/api/tidy/replay', {method:'POST',
          body: JSON.stringify({...args, household, version, preset})}));
      }
      if (id !== epoch) return;
      results = next;
      displayMap();
      $('#tidyTrace').replaceChildren(...results.map(trace));
      status.textContent = (compare === 'active' ? '甲乙生效规则对照' : compare ? '甲乙预设对照' : '单次回放') + ' · ' +
        setup.cases[args.scenario] + ' · 仅写入临时账本';
      saveFile.disabled = false;
    } catch (e) {
      if (id === epoch) clear(explain(e));
    } finally {
      if (id === epoch) busy(false);
    }
  }

  $('#tidyRun').onsubmit = e => { e.preventDefault(); simulate(false); };
  $('#tidyCompare').onclick = () => simulate('preset');
  activeButton.onclick = () => simulate('active');
  $('#tidyRun').oninput = () => clear('参数已更改，请重新回放。');
  $('#tidyRefresh').onclick = () => refresh(true);
  $('#tidyZones').oninput = () => {
    dirty = true;
    clear('区域有未保存更改，保存或重新读取后可回放。');
    busy(false);
  };
  $('#tidyZones').onsubmit = async e => {
    e.preventDefault();
    if (editor.disabled) return;
    const body = {revision:setup.revision};
    for (const key of zones) body[key] = {
      name:$('#tidyName' + key).value.trim(), enabled:$('#tidyEnabled' + key).checked,
    };
    busy(true);
    try {
      const res = await api('/api/tidy/zones', {method:'PUT', body:JSON.stringify(body)});
      Object.assign(setup, res);
      dirty = false;
      clear('双区设置已保存。');
    } catch (err) { clear(explain(err)); }
    finally { busy(false); }
  };
  saveFile.onclick = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(results, null, 2)], {type:'application/json'}));
    const a = document.createElement('a');
    a.href = url; a.download = 'epcare-tidy-simulation.json'; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  function reset() {
    ++epoch;
    setup = undefined;
    activeButton.hidden = true;
    dirty = false;
    profile.replaceChildren();
    $('#tidyRun').reset();
    $('#tidyZones').reset();
    $('#tidyMap').replaceChildren();
    clear('');
    busy(true);
  }
  return {refresh, reset};
})();
