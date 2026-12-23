// =============================================================================
// FTB Quests (1.20.1) + Quest Clusters (任务集) 实机高保真渲染与逻辑引擎
// 严格对照 FTBTeam/FTB-Quests (1.20.1/main) 与 rianfalltwilight-lab/quest-clusters 源码实现
// =============================================================================

(function () {
  'use strict';

  // ---------------------------------------------------------------------------
  // 1. 状态与全局索引
  // ---------------------------------------------------------------------------
  window.simMode = Boolean(window.IS_OFFLINE_EXPORT); // 离线导出默认开启实机模拟模式，也可随时切换全览
  window.completedQuests = new Set();
  window.startedQuests = new Set();
  window.clusterExpandState = new Map(); // clusterId -> boolean
  window.globalQuestIndex = new Map();   // questId -> { chapterKey, quest }
  window.hoveredCluster = null;
  window.hoveredImage = null;
  window.hoveredQuestLink = null;

  // FTB Quests 原版主题默认配色 (ftb_quests_theme.txt)
  const FTB_THEME = {
    questCompleted: '#56FF56',
    questStarted: '#00FFFF',
    questNotStarted: '#FFFFFF',
    questLocked: '#999999',
    lineCompleted: '#64DC64',
    lineUncompleted: '#CCA3A3',
    lineRequires: '#00C8C8',
    lineRequiredFor: '#C8C800',
  };

  function normId(id) {
    if (id == null) return '';
    let s = String(id).trim();
    if (s.startsWith('#')) s = s.slice(1).trim();
    if (s.length === 16 && /^[0-9a-fA-F]+$/.test(s)) return s.toUpperCase();
    return s;
  }

  function argbToCss(argb, fallbackAlpha = 1.0) {
    if (!argb || typeof argb !== 'string') return `rgba(59, 66, 82, ${fallbackAlpha})`;
    let h = argb.trim().replace(/^#/, '');
    if (h.length === 6) h = 'FF' + h;
    if (h.length !== 8 || !/^[0-9a-fA-F]{8}$/.test(h)) return `rgba(59, 66, 82, ${fallbackAlpha})`;
    const a = (parseInt(h.slice(0, 2), 16) / 255) * fallbackAlpha;
    const r = parseInt(h.slice(2, 4), 16);
    const g = parseInt(h.slice(4, 6), 16);
    const b = parseInt(h.slice(6, 8), 16);
    return `rgba(${r}, ${g}, ${b}, ${a.toFixed(3)})`;
  }

  function storageKey() {
    const name = (window.allData && window.allData.pack_name) || 'default';
    return `ftb_quest_sim_progress::${name}`;
  }

  function loadSimProgress() {
    try {
      const raw = localStorage.getItem(storageKey());
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed.completed)) {
          window.completedQuests = new Set(parsed.completed.map(normId));
        }
        if (Array.isArray(parsed.started)) {
          window.startedQuests = new Set(parsed.started.map(normId));
        }
      }
    } catch (_) {}
  }

  function saveSimProgress() {
    try {
      localStorage.setItem(storageKey(), JSON.stringify({
        completed: Array.from(window.completedQuests),
        started: Array.from(window.startedQuests),
      }));
    } catch (_) {}
  }

  window.resetSimProgress = function () {
    window.completedQuests.clear();
    window.startedQuests.clear();
    saveSimProgress();
    renderSidebar();
    render();
    showToast('已重置实机模拟进度');
  };

  window.toggleSimMode = function (forceVal) {
    window.simMode = typeof forceVal === 'boolean' ? forceVal : !window.simMode;
    updateModeUI();
    renderSidebar();
    render();
    showToast(window.simMode
      ? '🎮 已切换至「实机模拟模式」：严格遵循 FTB Quests & Quest Clusters 游戏可见性与解锁规则'
      : '🛠️ 已切换至「作者全览模式」：显示所有隐藏任务、开发图片与未解锁章节');
  };

  function updateModeUI() {
    const btn = document.getElementById('btn-sim-mode');
    if (btn) {
      btn.textContent = window.simMode ? '🎮 实机模拟' : '🛠️ 作者全览';
      btn.classList.toggle('primary', window.simMode);
    }
    const resetBtn = document.getElementById('btn-reset-sim');
    if (resetBtn) {
      resetBtn.style.display = window.simMode ? 'inline-flex' : 'none';
    }
    // 离线导出时隐藏依赖本地后端的按钮
    if (window.IS_OFFLINE_EXPORT) {
      document.querySelectorAll('.server-only-btn').forEach(el => {
        el.style.display = 'none';
      });
    }
  }

  // ---------------------------------------------------------------------------
  // 2. 全局索引与 Quest Clusters 访问器
  // ---------------------------------------------------------------------------
  window.rebuildGlobalIndexes = function () {
    window.globalQuestIndex.clear();
    const chapters = (window.allData && window.allData.chapters) || {};
    for (const [chKey, ch] of Object.entries(chapters)) {
      for (const q of (ch.quests || [])) {
        const nid = normId(q.id);
        if (nid) {
          window.globalQuestIndex.set(nid, { chapterKey: chKey, quest: q, chapter: ch });
        }
      }
    }

    // 初始化任务集展开状态（严格遵循 default_expanded，缺省为 true）
    const qc = getQCData();
    if (qc && qc.clusters) {
      for (const list of Object.values(qc.clusters)) {
        for (const c of (list || [])) {
          const cid = normId(c.id);
          if (cid && !window.clusterExpandState.has(cid)) {
            window.clusterExpandState.set(cid, c.default_expanded !== false);
          }
        }
      }
    }

    // 应用侧边栏背景 (editor/book.snbt -> sidebar_background)
    const sb = document.getElementById('sidebar');
    const sbTex = qc && qc.editor_book && qc.editor_book.sidebar_background;
    if (sb && sbTex) {
      const src = getTextureSrc(sbTex);
      if (src) {
        sb.style.backgroundImage = `linear-gradient(rgba(18,19,24,0.78), rgba(18,19,24,0.88)), url("${src}")`;
        sb.style.backgroundSize = 'cover';
        sb.style.backgroundPosition = 'center';
      }
    }
  };

  function getQCData() {
    return (window.allData && window.allData.quest_clusters) || {};
  }

  function getChapterClusters(chKey) {
    const qc = getQCData();
    return (qc.clusters && qc.clusters[chKey]) || [];
  }

  function getChapterEditor(chKey) {
    const qc = getQCData();
    return (qc.editor_chapters && qc.editor_chapters[chKey]) || {};
  }

  function isClusterExpanded(cluster) {
    const cid = normId(cluster.id);
    if (window.clusterExpandState.has(cid)) {
      return window.clusterExpandState.get(cid);
    }
    return cluster.default_expanded !== false;
  }

  window.toggleAllClusters = function (expand) {
    const list = getChapterClusters(currentChapterKey);
    if (!list.length) {
      showToast('当前章节没有 Quest Clusters 任务集');
      return;
    }
    list.forEach(c => window.clusterExpandState.set(normId(c.id), Boolean(expand)));
    render();
    showToast(expand ? `已展开本章节全部 ${list.length} 个任务集` : `已折叠本章节全部 ${list.length} 个任务集`);
  };

  // ---------------------------------------------------------------------------
  // 3. FTB Quests 1.20.1 严格实机逻辑 (Quest.java / TeamData.java / EditorRules.java)
  // ---------------------------------------------------------------------------
  function isQuestCompleted(questId) {
    return window.completedQuests.has(normId(questId));
  }

  function isQuestStarted(questId) {
    const nid = normId(questId);
    return window.completedQuests.has(nid) || window.startedQuests.has(nid);
  }

  function getQuestProgressionMode(q, ch) {
    const qm = q.progression_mode;
    if (qm && qm !== 'default') return qm;
    const cm = ch && ch.progression_mode;
    if (cm && cm !== 'default') return cm;
    const dm = window.allData && window.allData.data && window.allData.data.progression_mode;
    return dm || 'linear';
  }

  function resolveTristate(val, chapterDefault, fallback = false) {
    if (val === true || val === 1) return true;
    if (val === false || val === 0) return false;
    if (chapterDefault === true || chapterDefault === 1) return true;
    if (chapterDefault === false || chapterDefault === 0) return false;
    return fallback;
  }

  function evaluateDependencies(q, checkerFn, useCompletionMode) {
    const deps = (q.dependencies || []).map(normId).filter(id => window.globalQuestIndex.has(id));
    if (deps.length === 0) return true;

    const minReq = parseInt(q.min_required_dependencies || 0, 10);
    if (minReq > 0) {
      let count = 0;
      for (const depId of deps) {
        if (checkerFn(depId)) count++;
      }
      return count >= minReq;
    }

    const req = String(q.dependency_requirement || 'all_completed').toLowerCase();
    const needOne = req === 'one_completed' || req === 'one_started';
    if (needOne) {
      return deps.some(checkerFn);
    }
    return deps.every(checkerFn);
  }

  function areDependenciesComplete(q) {
    const req = String(q.dependency_requirement || 'all_completed').toLowerCase();
    const needCompleted = req !== 'all_started' && req !== 'one_started';
    return evaluateDependencies(q, needCompleted ? isQuestCompleted : isQuestStarted, true);
  }

  function isQuestVisible(q, visited = new Set()) {
    if (!window.simMode) return true;
    const nid = normId(q.id);
    if (visited.has(nid)) return true; // 防止循环依赖死递归
    visited.add(nid);

    const entry = window.globalQuestIndex.get(nid);
    const ch = entry ? entry.chapter : null;

    // 1. invisible / invisible_until_tasks
    if (q.invisible && !isQuestCompleted(nid)) {
      const untilTasks = parseInt(q.invisible_until_tasks || 0, 10);
      if (untilTasks <= 0) return false;
      // 模拟模式下无单任务粒度拆分，视为未完成隐藏
      return false;
    }

    // 2. 无前置依赖 -> 直接可见
    const deps = (q.dependencies || []).map(normId).filter(id => window.globalQuestIndex.has(id));
    if (deps.length === 0) return true;

    // 3. hide_until_deps_complete
    const hideComplete = resolveTristate(
      q.hide_until_deps_complete,
      ch && ch.hide_quest_until_deps_complete,
      false
    );
    if (hideComplete) {
      return areDependenciesComplete(q);
    }

    // 4. hide_until_deps_visible (兼容旧字段 hide)
    const rawHideVis = q.hide_until_deps_visible !== undefined ? q.hide_until_deps_visible : q.hide;
    const hideVisible = resolveTristate(
      rawHideVis,
      ch && ch.hide_quest_until_deps_visible,
      false
    );
    if (hideVisible) {
      return evaluateDependencies(q, depId => {
        const depEntry = window.globalQuestIndex.get(depId);
        return depEntry ? isQuestVisible(depEntry.quest, new Set(visited)) : false;
      }, false);
    }

    // 5. 默认回退：任意前置可见则可见
    return deps.some(depId => {
      const depEntry = window.globalQuestIndex.get(depId);
      return depEntry ? isQuestVisible(depEntry.quest, new Set(visited)) : false;
    });
  }

  function canStartQuest(q, ch) {
    if (getQuestProgressionMode(q, ch) === 'flexible') return true;
    return areDependenciesComplete(q);
  }

  // Quest Clusters EditorRules.prerequisitesMet(chapter, data)
  function isChapterUnlocked(chKey) {
    if (!window.simMode) return true;
    const ed = getChapterEditor(chKey);
    const prereqs = ed.prerequisites || [];
    if (!prereqs.length) return true;
    return prereqs.every(pid => {
      const npid = normId(pid);
      const entry = window.globalQuestIndex.get(npid);
      if (!entry || entry.chapterKey === chKey) return false;
      return isQuestCompleted(npid);
    });
  }

  // 评估 quest_clusters:cluster 任务目标进度
  function evaluateClusterTask(task, ownerQuestId) {
    const targetClusterId = normId(task.cluster);
    const qc = getQCData();
    let targetCluster = null;
    for (const list of Object.values(qc.clusters || {})) {
      for (const c of (list || [])) {
        if (normId(c.id) === targetClusterId) {
          targetCluster = c;
          break;
        }
      }
      if (targetCluster) break;
    }
    if (!targetCluster) return { completed: 0, total: 0, required: parseInt(task.required || 0, 10), title: targetClusterId };
    const selfId = normId(ownerQuestId);
    const questMembers = (targetCluster.members || [])
      .map(normId)
      .filter(id => id !== selfId && window.globalQuestIndex.has(id));
    const done = questMembers.filter(isQuestCompleted).length;
    const req = parseInt(task.required || 0, 10) > 0 ? parseInt(task.required, 10) : questMembers.length;
    return { completed: done, total: questMembers.length, required: req, title: targetCluster.title || targetClusterId };
  }

  window.toggleQuestCompletion = function (questId) {
    const nid = normId(questId);
    if (window.completedQuests.has(nid)) {
      window.completedQuests.delete(nid);
    } else {
      window.completedQuests.add(nid);
    }
    saveSimProgress();
    renderSidebar();
    render();
    const entry = window.globalQuestIndex.get(nid);
    if (entry && document.getElementById('modal-overlay').classList.contains('open')) {
      openQuestModal(entry.quest);
    }
  };

  // ---------------------------------------------------------------------------
  // 4. Canvas 贴图辅助 & Quest Enhance 画布元素解析
  // ---------------------------------------------------------------------------
  function getQuestIconSrc(q) {
    const qid = String(q.id);
    if (window.EMBEDDED_TEXTURES && window.EMBEDDED_TEXTURES[`quest:${qid}`]) {
      return window.EMBEDDED_TEXTURES[`quest:${qid}`];
    }
    if (window.IS_OFFLINE_EXPORT) {
      return (window.EMBEDDED_TEXTURES && window.EMBEDDED_TEXTURES['tex:ftbquests:book']) || '';
    }
    return `/api/quest_icon?ch=${encodeURIComponent(currentChapterKey)}&id=${encodeURIComponent(qid)}&_t=${APP_BUILD_ID}`;
  }

  function parseCanvasElement(clickStr) {
    if (!clickStr || typeof clickStr !== 'string') return null;
    const s = clickStr.trim();
    if (!s.startsWith('quest_enhance:')) return null;
    const body = s.slice('quest_enhance:'.length);
    if (body.startsWith('text_v3:')) {
      const rest = body.slice('text_v3:'.length);
      const p1 = rest.indexOf(':');
      const p2 = p1 >= 0 ? rest.indexOf(':', p1 + 1) : -1;
      if (p1 >= 0 && p2 >= 0) {
        const scale = Math.max(0.05, Math.min(10.0, parseFloat(rest.slice(0, p1)) || 1.0));
        const fontLen = parseInt(rest.slice(p1 + 1, p2), 10) || 0;
        const tail = rest.slice(p2 + 1);
        return { kind: 'text', scale, font: tail.slice(0, fontLen) || 'minecraft:default', text: tail.slice(fontLen) };
      }
    }
    if (body.startsWith('text_v2:')) {
      const rest = body.slice('text_v2:'.length);
      const p1 = rest.indexOf(':');
      if (p1 >= 0) {
        const fontLen = parseInt(rest.slice(0, p1), 10) || 0;
        const tail = rest.slice(p1 + 1);
        return { kind: 'text', scale: 1.0, font: tail.slice(0, fontLen) || 'minecraft:default', text: tail.slice(fontLen) };
      }
    }
    if (body.startsWith('text:')) {
      return { kind: 'text', scale: 1.0, font: 'minecraft:default', text: body.slice('text:'.length) };
    }
    if (body.startsWith('gif_v1:')) return { kind: 'gif', resource: body.slice('gif_v1:'.length) };
    if (body.startsWith('video_v1:')) return { kind: 'video', path: body.slice('video_v1:'.length) };
    if (body.startsWith('decorative_anchor:')) return { kind: 'decorative_anchor', uuid: body.slice('decorative_anchor:'.length) };
    return null;
  }

  // ---------------------------------------------------------------------------
  // 5. 计算当前章节可见性、任务集折叠成员与几何包围盒
  // ---------------------------------------------------------------------------
  function computeChapterLayoutState() {
    const ch = (window.allData && window.allData.chapters && window.allData.chapters[currentChapterKey]) || {};
    const clusters = getChapterClusters(currentChapterKey);
    const hiddenByCluster = new Set();
    const memberToCollapsedCluster = new Map(); // memberId -> cluster

    for (const c of clusters) {
      if (!isClusterExpanded(c)) {
        for (const m of (c.members || [])) {
          const nm = normId(m);
          hiddenByCluster.add(nm);
          memberToCollapsedCluster.set(nm, c);
        }
      }
    }

    const visibleQuests = (ch.quests || []).filter(q => {
      const nid = normId(q.id);
      if (hiddenByCluster.has(nid)) return false;
      return isQuestVisible(q);
    });

    const visibleLinks = (ch.quest_links || []).filter(ql => {
      const lid = normId(ql.id);
      if (lid && hiddenByCluster.has(lid)) return false;
      const targetEntry = window.globalQuestIndex.get(normId(ql.linked_quest));
      if (!targetEntry) return !window.simMode;
      return isQuestVisible(targetEntry.quest);
    });

    const visibleImages = (ch.images || [])
      .map((img, idx) => ({ img, idx }))
      .filter(({ img }) => {
        const iid = normId(img.id);
        if (iid && hiddenByCluster.has(iid)) return false;
        const elem = parseCanvasElement(img.click);
        if (elem && elem.kind === 'decorative_anchor' && window.simMode) return false;
        if (window.simMode) {
          if (img.dev) return false;
          if (img.dependency && !isQuestCompleted(img.dependency)) return false;
        }
        return true;
      })
      .sort((a, b) => (parseInt(a.img.order || 0, 10) - parseInt(b.img.order || 0, 10)) || (a.idx - b.idx))
      .map(x => x.img);

    return {
      chapter: ch,
      clusters,
      hiddenByCluster,
      memberToCollapsedCluster,
      visibleQuests,
      visibleLinks,
      visibleImages,
    };
  }

  function getClusterBoxScreenRect(c) {
    const pos = worldToScreen(parseFloat(c.x || 0), parseFloat(c.y || 0));
    const w = Math.max(4, parseFloat(c.width || 3.0) * GRID_SPACING * zoom);
    const h = Math.max(4, parseFloat(c.height || 1.0) * GRID_SPACING * zoom);
    return { x: pos.x - w / 2, y: pos.y - h / 2, w, h, cx: pos.x, cy: pos.y };
  }

  function getExpandedClusterFrameRect(c, ch) {
    const memberSet = new Set((c.members || []).map(normId));
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    let count = 0;

    for (const q of (ch.quests || [])) {
      if (!memberSet.has(normId(q.id))) continue;
      if (!isQuestVisible(q)) continue;
      const p = worldToScreen(parseFloat(q.x || 0), parseFloat(q.y || 0));
      const half = (BASE_QUEST_SIZE * parseFloat(q.size || 1.0) * zoom) / 2;
      minX = Math.min(minX, p.x - half);
      maxX = Math.max(maxX, p.x + half);
      minY = Math.min(minY, p.y - half);
      maxY = Math.max(maxY, p.y + half);
      count++;
    }
    for (const ql of (ch.quest_links || [])) {
      if (!memberSet.has(normId(ql.id))) continue;
      const p = worldToScreen(parseFloat(ql.x || 0), parseFloat(ql.y || 0));
      const half = (BASE_QUEST_SIZE * parseFloat(ql.size || 1.0) * zoom) / 2;
      minX = Math.min(minX, p.x - half);
      maxX = Math.max(maxX, p.x + half);
      minY = Math.min(minY, p.y - half);
      maxY = Math.max(maxY, p.y + half);
      count++;
    }
    for (const img of (ch.images || [])) {
      if (!memberSet.has(normId(img.id))) continue;
      const p = worldToScreen(parseFloat(img.x || 0), parseFloat(img.y || 0));
      const iw = parseFloat(img.width || 1.0) * GRID_SPACING * zoom;
      const ih = parseFloat(img.height || 1.0) * GRID_SPACING * zoom;
      const corner = img.corner === true || img.align_to_corner === true;
      const lx = corner ? p.x : p.x - iw / 2;
      const ty = corner ? p.y : p.y - ih / 2;
      minX = Math.min(minX, lx);
      maxX = Math.max(maxX, lx + iw);
      minY = Math.min(minY, ty);
      maxY = Math.max(maxY, ty + ih);
      count++;
    }

    if (count === 0) {
      return getClusterBoxScreenRect(c);
    }
    const pad = Math.max(10, 14 * zoom);
    const stripH = Math.max(20, Math.min(30, 24 * zoom));
    return {
      x: minX - pad,
      y: minY - pad - stripH,
      w: (maxX - minX) + pad * 2,
      h: (maxY - minY) + pad * 2 + stripH,
      stripH,
      cx: (minX + maxX) / 2,
      cy: (minY + maxY) / 2,
    };
  }

  function getClusterStats(c) {
    const members = (c.members || []).map(normId).filter(id => window.globalQuestIndex.has(id));
    const completed = members.filter(isQuestCompleted).length;
    return { completed, total: members.length };
  }

  // ---------------------------------------------------------------------------
  // 6. 覆写主渲染管线：背景 -> 展开任务集框 -> 章节图片 -> 装饰线 -> 依赖线(含折叠重定向) -> 任务节点/链接 -> 折叠任务集盒
  // ---------------------------------------------------------------------------
  window.render = function () {
    const w = container.clientWidth;
    const h = container.clientHeight;
    ctx.clearRect(0, 0, w, h);
    hasAnimatedTextures = false;

    const state = computeChapterLayoutState();
    const ch = state.chapter;
    const ed = getChapterEditor(currentChapterKey);

    // 1. 网格背景 + Quest Clusters 章节自定义背景 (editor/<chapter>.snbt)
    drawGrid(w, h);
    if (ed && ed.background) {
      const bgImg = getTexture(`/api/texture?id=${encodeURIComponent(ed.background)}`, `tex:${ed.background}`);
      if (bgImg && bgImg.complete && bgImg.naturalWidth > 0) {
        ctx.save();
        ctx.globalAlpha = 0.55;
        const scale = Math.max(w / bgImg.naturalWidth, h / bgImg.naturalHeight);
        const dw = bgImg.naturalWidth * scale;
        const dh = bgImg.naturalHeight * scale;
        ctx.drawImage(bgImg, (w - dw) / 2, (h - dh) / 2, dw, dh);
        ctx.restore();
      }
    }

    // 2. 展开状态的任务集外框 (ClusterFrameWidget)
    for (const c of state.clusters) {
      if (isClusterExpanded(c)) {
        drawExpandedClusterFrame(c, ch);
      }
    }

    // 3. 章节图片与画布文本 (按 order 升序)
    drawVisibleChapterImages(state.visibleImages);

    // 4. Quest Clusters Editor 装饰线条 (decorative_lines)
    drawDecorativeLines(ch, ed);

    if ((!state.visibleQuests.length) && (!state.clusters.length) && (!state.visibleLinks.length)) {
      ctx.fillStyle = '#8c92a5';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(window.simMode ? '当前章节暂无已解锁的可见任务（可切换「作者全览」查看）' : '当前章节暂无任务节点', w / 2, h / 2);
      return;
    }

    // 5. 依赖连线（直线 + 折叠任务集自动重定向与合并，严格对照 ClusterEdges.java & QuestPanel.java）
    drawGameFaithfulDependencyLines(state, ed);

    // 6. 框选虚线框
    if (isBoxSelecting) {
      ctx.save();
      ctx.strokeStyle = '#5c85ff';
      ctx.fillStyle = 'rgba(92, 133, 255, 0.15)';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      const bx = Math.min(boxSelectStart.x, boxSelectCurrent.x);
      const by = Math.min(boxSelectStart.y, boxSelectCurrent.y);
      const bw = Math.abs(boxSelectStart.x - boxSelectCurrent.x);
      const bh = Math.abs(boxSelectStart.y - boxSelectCurrent.y);
      ctx.fillRect(bx, by, bw, bh);
      ctx.strokeRect(bx, by, bw, bh);
      ctx.restore();
    }

    // 7. 绘制可见任务节点与 Quest Links
    const defaultShape = (ch.default_quest_shape || (window.allData && window.allData.data && window.allData.data.default_quest_shape) || 'circle').toLowerCase();
    state.visibleQuests.forEach(q => drawGameFaithfulQuestNode(q, ch, defaultShape, false));
    state.visibleLinks.forEach(ql => drawQuestLinkNode(ql, ch, defaultShape));

    // 8. 折叠状态的任务集盒子 (ClusterBoxWidget)
    for (const c of state.clusters) {
      if (!isClusterExpanded(c)) {
        drawCollapsedClusterBox(c);
      }
    }

    // 9. 状态栏与动图心跳
    const zoomEl = document.getElementById('stat-zoom');
    if (zoomEl) zoomEl.innerText = Math.round(zoom * 100) + '%';
    if (hasAnimatedTextures && !animTimer) {
      animTimer = setTimeout(() => { animTimer = null; render(); }, 130);
    }
  };

  function drawExpandedClusterFrame(c, ch) {
    const rect = getExpandedClusterFrameRect(c, ch);
    const st = c.style || {};
    const stats = getClusterStats(c);
    const frameColor = st.frame_color || c.color || '#FF3B4252';
    const isHovered = hoveredCluster && normId(hoveredCluster.id) === normId(c.id);

    ctx.save();
    // 半透明区域背景
    ctx.fillStyle = argbToCss(frameColor, 0.22);
    ctx.strokeStyle = st.border_color ? argbToCss(st.border_color, 0.9) : (isHovered ? '#ffd23f' : argbToCss(frameColor, 0.78));
    ctx.lineWidth = isHovered ? 2 : 1.5;
    ctx.beginPath();
    ctx.roundRect(rect.x, rect.y, rect.w, rect.h, 6);
    ctx.fill();
    ctx.stroke();

    // 顶部标题条（点击可折叠）
    const stripH = rect.stripH || 24;
    ctx.fillStyle = argbToCss(frameColor, 0.78);
    ctx.beginPath();
    ctx.roundRect(rect.x, rect.y, rect.w, stripH, [6, 6, 0, 0]);
    ctx.fill();

    // 标题文字与折叠符号
    ctx.fillStyle = st.title_color ? argbToCss(st.title_color, 1.0) : '#ffffff';
    ctx.font = `bold ${Math.max(10, Math.min(13, 12 * zoom))}px sans-serif`;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    const titleStr = `−  ${stripColorCodes(c.title || '任务集')}`;
    ctx.fillText(titleStr, rect.x + 8, rect.y + stripH / 2, Math.max(20, rect.w - 75));

    // 右侧进度角标
    if (stats.total > 0) {
      const badge = window.simMode ? `${stats.completed}/${stats.total}` : `${stats.total} 项`;
      ctx.fillStyle = (window.simMode && stats.completed === stats.total) ? '#56FF56' : 'rgba(255,255,255,0.85)';
      ctx.font = `bold ${Math.max(9, Math.min(11, 10 * zoom))}px monospace`;
      ctx.textAlign = 'right';
      ctx.fillText(badge, rect.x + rect.w - 8, rect.y + stripH / 2);
    }
    ctx.restore();
  }

  function drawCollapsedClusterBox(c) {
    const rect = getClusterBoxScreenRect(c);
    const st = c.style || {};
    const stats = getClusterStats(c);
    const isHovered = hoveredCluster && normId(hoveredCluster.id) === normId(c.id);
    const allDone = window.simMode && stats.total > 0 && stats.completed === stats.total;

    ctx.save();
    // 盒体底色
    ctx.fillStyle = argbToCss(c.color || '#FF3B4252', 0.92);
    ctx.beginPath();
    ctx.roundRect(rect.x, rect.y, rect.w, rect.h, 6);
    ctx.fill();

    // 自定义背景贴图
    if (st.background) {
      const bgImg = getTexture(`/api/texture?id=${encodeURIComponent(st.background)}`, `tex:${st.background}`);
      if (bgImg && bgImg.complete && bgImg.naturalWidth > 0) {
        ctx.save();
        ctx.clip();
        ctx.globalAlpha = 0.45;
        ctx.drawImage(bgImg, rect.x, rect.y, rect.w, rect.h);
        ctx.restore();
      }
    }

    // 进度条底边（实机模拟模式）
    if (window.simMode && stats.total > 0) {
      const ratio = stats.completed / stats.total;
      ctx.fillStyle = allDone ? '#56FF56' : '#5c85ff';
      ctx.fillRect(rect.x + 2, rect.y + rect.h - 4, Math.max(0, (rect.w - 4) * ratio), 3);
    }

    // 边框
    ctx.strokeStyle = isHovered
      ? '#ffd23f'
      : (st.border_color ? argbToCss(st.border_color, 1.0) : (allDone ? '#56FF56' : 'rgba(255,255,255,0.45)'));
    ctx.lineWidth = isHovered ? 2.2 : 1.5;
    ctx.beginPath();
    ctx.roundRect(rect.x, rect.y, rect.w, rect.h, 6);
    ctx.stroke();

    // 文字内容
    const padX = 10;
    const titleFont = Math.max(10, Math.min(14, 12 * zoom));
    const subFont = Math.max(9, Math.min(11, 10 * zoom));
    ctx.fillStyle = st.title_color ? argbToCss(st.title_color, 1.0) : '#ffffff';
    ctx.font = `bold ${titleFont}px sans-serif`;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';

    const hasSub = Boolean(c.subtitle) && rect.h >= 28;
    const titleY = hasSub ? rect.y + rect.h * 0.37 : rect.y + rect.h * 0.5;
    ctx.fillText(`+  ${stripColorCodes(c.title || '任务集')}`, rect.x + padX, titleY, Math.max(20, rect.w - 68));

    if (hasSub) {
      ctx.fillStyle = st.subtitle_color ? argbToCss(st.subtitle_color, 1.0) : '#bbbbbb';
      ctx.font = `${subFont}px sans-serif`;
      ctx.fillText(stripColorCodes(c.subtitle), rect.x + padX + 14, rect.y + rect.h * 0.70, Math.max(20, rect.w - 68));
    }

    // 右侧成员计数
    if (stats.total > 0) {
      const badge = window.simMode ? `${stats.completed}/${stats.total}` : `${stats.total} 项`;
      ctx.fillStyle = allDone ? '#56FF56' : 'rgba(255,255,255,0.85)';
      ctx.font = `bold ${Math.max(9, Math.min(11, 10 * zoom))}px monospace`;
      ctx.textAlign = 'right';
      ctx.fillText(badge, rect.x + rect.w - 10, rect.y + rect.h * 0.5);
    }
    ctx.restore();
  }

  function drawVisibleChapterImages(images) {
    for (const imgData of images) {
      const elem = parseCanvasElement(imgData.click);
      const ix = parseFloat(imgData.x || 0);
      const iy = parseFloat(imgData.y || 0);
      const iw = parseFloat(imgData.width || 1.0) * GRID_SPACING * zoom;
      const ih = parseFloat(imgData.height || 1.0) * GRID_SPACING * zoom;
      const pos = worldToScreen(ix, iy);
      const alignCorner = imgData.corner === true || imgData.align_to_corner === true;

      // Quest Clusters Editor 画布文字元素 (quest_enhance:text_v3 / text_v2 / text)
      if (elem && elem.kind === 'text') {
        ctx.save();
        ctx.translate(pos.x, pos.y);
        if (imgData.rotation) ctx.rotate((parseFloat(imgData.rotation) * Math.PI) / 180);
        const fontSize = Math.max(10, 14 * elem.scale * zoom);
        ctx.font = `bold ${fontSize}px sans-serif`;
        ctx.fillStyle = '#e0e4f0';
        ctx.textAlign = alignCorner ? 'left' : 'center';
        ctx.textBaseline = alignCorner ? 'top' : 'middle';
        const lines = stripColorCodes(elem.text).split('\n');
        lines.forEach((ln, i) => ctx.fillText(ln, 0, i * fontSize * 1.25));
        ctx.restore();
        continue;
      }

      if (!imgData.image) continue;
      const url = `/api/texture?id=${encodeURIComponent(imgData.image)}`;
      const img = getTexture(url, `tex:${imgData.image}`);

      ctx.save();
      ctx.imageSmoothingEnabled = false;
      const baseAlpha = (imgData.alpha != null ? parseFloat(imgData.alpha) / 255 : 1.0);
      const devHiddenInAuthor = !window.simMode && (imgData.dev || (imgData.dependency && !isQuestCompleted(imgData.dependency)));
      ctx.globalAlpha = devHiddenInAuthor ? Math.min(baseAlpha, 0.45) : baseAlpha;

      ctx.translate(pos.x, pos.y);
      if (imgData.rotation) ctx.rotate((parseFloat(imgData.rotation) * Math.PI) / 180);
      const dx = alignCorner ? 0 : -iw / 2;
      const dy = alignCorner ? 0 : -ih / 2;

      if (img && img.complete && img.naturalWidth > 0) {
        drawMinecraftTexture(ctx, img, dx, dy, iw, ih, true);
      } else {
        ctx.strokeStyle = 'rgba(255,255,255,0.12)';
        ctx.setLineDash([3, 3]);
        ctx.strokeRect(dx, dy, iw, ih);
      }
      ctx.restore();
    }
  }

  function resolveNodeKeyPos(nodeKey, ch) {
    if (!nodeKey || typeof nodeKey !== 'string') return null;
    if (nodeKey.startsWith('q:')) {
      const id = normId(nodeKey.slice(2));
      const q = (ch.quests || []).find(item => normId(item.id) === id);
      if (q) return worldToScreen(parseFloat(q.x || 0), parseFloat(q.y || 0));
    } else if (nodeKey.startsWith('l:')) {
      const id = normId(nodeKey.slice(2));
      const ql = (ch.quest_links || []).find(item => normId(item.id) === id);
      if (ql) return worldToScreen(parseFloat(ql.x || 0), parseFloat(ql.y || 0));
    } else if (nodeKey.startsWith('a:')) {
      const uuid = nodeKey.slice(2);
      const img = (ch.images || []).find(item => typeof item.click === 'string' && item.click.includes(uuid));
      if (img) return worldToScreen(parseFloat(img.x || 0), parseFloat(img.y || 0));
    }
    return null;
  }

  function drawDecorativeLines(ch, ed) {
    if (!ed || !Array.isArray(ed.decorative_lines) || !ed.decorative_lines.length) return;
    const qc = getQCData();
    const presets = {};
    for (const p of ((qc.editor_book && qc.editor_book.line_presets) || [])) {
      presets[p.id] = p;
    }
    const defaultPreset = presets[ed.line_preset] || { color: '#AA99AACC', width: 1.0, routing: 'straight' };

    ctx.save();
    for (const dl of ed.decorative_lines) {
      const nodes = dl.nodes || [];
      const pts = nodes.map(nk => resolveNodeKeyPos(nk, ch)).filter(Boolean);
      if (pts.length < 2) continue;
      ctx.strokeStyle = argbToCss(defaultPreset.color || '#AA99AACC', 0.85);
      ctx.lineWidth = Math.max(1.5, 2.5 * parseFloat(defaultPreset.width || 1.0) * zoom);
      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 1; i < pts.length; i++) {
        if (defaultPreset.routing === 'orthogonal') {
          const midX = (pts[i - 1].x + pts[i].x) / 2;
          ctx.lineTo(midX, pts[i - 1].y);
          ctx.lineTo(midX, pts[i].y);
          ctx.lineTo(pts[i].x, pts[i].y);
        } else {
          ctx.lineTo(pts[i].x, pts[i].y);
        }
      }
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawGameFaithfulDependencyLines(state, ed) {
    const ch = state.chapter;
    const questMap = new Map();
    (ch.quests || []).forEach(q => questMap.set(normId(q.id), q));

    // Editor hidden_lines 索引
    const hiddenLineMap = new Map();
    for (const hl of ((ed && ed.hidden_lines) || [])) {
      const k = `${hl.source}->${hl.dependency}`;
      hiddenLineMap.set(k, Boolean(hl.reveal_on_hover));
    }

    const chDefaultHide = Boolean(ch.default_hide_dependency_lines);
    const mergedEdges = new Map(); // edgeKey -> { from, to, isCompleted, isAvailable, isRequires, isRequiredFor, rerouted }

    function resolveAnchor(qid) {
      const nid = normId(qid);
      const collapsed = state.memberToCollapsedCluster.get(nid);
      if (collapsed) {
        const r = getClusterBoxScreenRect(collapsed);
        return { key: `C:${normId(collapsed.id)}`, x: r.cx, y: r.cy, cluster: collapsed };
      }
      const q = questMap.get(nid);
      if (!q || !isQuestVisible(q)) return null;
      const p = worldToScreen(parseFloat(q.x || 0), parseFloat(q.y || 0));
      return { key: `Q:${nid}`, x: p.x, y: p.y, quest: q };
    }

    for (const q of (ch.quests || [])) {
      const qid = normId(q.id);
      if (window.simMode && !isQuestVisible(q) && !state.memberToCollapsedCluster.has(qid)) continue;

      const hideOwn = resolveTristate(q.hide_dependency_lines, chDefaultHide, false);
      const isQHovered = hoveredQuest && normId(hoveredQuest.id) === qid;
      const isQSelected = selectedQuestIds.has(q.id);

      const toAnchor = resolveAnchor(qid);
      if (!toAnchor) continue;

      for (const rawDep of (q.dependencies || [])) {
        const depId = normId(rawDep);
        const parent = questMap.get(depId);
        if (!parent) continue;
        if (window.simMode && !isQuestVisible(parent) && !state.memberToCollapsedCluster.has(depId)) continue;

        const isDepHovered = hoveredQuest && normId(hoveredQuest.id) === depId;
        const isDepSelected = selectedQuestIds.has(parent.id);
        const hoverRelated = isQHovered || isDepHovered || isQSelected || isDepSelected;

        // 严格遵守 hide_dependency_lines & hide_dependent_lines
        if (hideOwn && !isQHovered && !isQSelected) continue;
        if (parent.hide_dependent_lines && !hoverRelated) continue;

        // Quest Clusters Editor hidden_lines 规则
        const hlKey = `q:${qid.toLowerCase()}->q:${depId.toLowerCase()}`;
        if (hiddenLineMap.has(hlKey)) {
          const revealOnHover = hiddenLineMap.get(hlKey);
          if (!revealOnHover || !hoverRelated) continue;
        }

        const fromAnchor = resolveAnchor(depId);
        if (!fromAnchor) continue;

        // ClusterEdges: 跳过折叠任务集内部自环
        if (fromAnchor.key === toAnchor.key) continue;

        const edgeKey = `${fromAnchor.key}->${toAnchor.key}`;
        const depDone = isQuestCompleted(depId);
        const avail = canStartQuest(q, ch);
        const prev = mergedEdges.get(edgeKey);
        if (!prev) {
          mergedEdges.set(edgeKey, {
            from: fromAnchor,
            to: toAnchor,
            isCompleted: depDone,
            isAvailable: avail,
            isRequires: isQHovered || isQSelected,
            isRequiredFor: isDepHovered || isDepSelected,
            rerouted: Boolean(fromAnchor.cluster || toAnchor.cluster),
          });
        } else {
          prev.isCompleted = prev.isCompleted && depDone;
          prev.isAvailable = prev.isAvailable || avail;
          prev.isRequires = prev.isRequires || isQHovered || isQSelected;
          prev.isRequiredFor = prev.isRequiredFor || isDepHovered || isDepSelected;
        }
      }
    }

    // 绘制直线连线（FTB Quests 原版与 Quest Clusters ClusterLinesWidget 均为直线，无贝塞尔）
    for (const edge of mergedEdges.values()) {
      const p1 = edge.from;
      const p2 = edge.to;
      const dx = p2.x - p1.x;
      const dy = p2.y - p1.y;
      const len = Math.hypot(dx, dy);
      if (len < 2) continue;

      let strokeColor = FTB_THEME.lineUncompleted;
      let alpha = 0.72;
      if (edge.isRequires) {
        strokeColor = FTB_THEME.lineRequires;
        alpha = 0.95;
      } else if (edge.isRequiredFor) {
        strokeColor = FTB_THEME.lineRequiredFor;
        alpha = 0.95;
      } else if (window.simMode && edge.isCompleted) {
        strokeColor = FTB_THEME.lineCompleted;
        alpha = 0.9;
      } else if (window.simMode && !edge.isAvailable) {
        alpha = 0.35;
      }

      const lineW = Math.max(2.2, 4.2 * zoom);
      ctx.save();
      ctx.globalAlpha = alpha;

      // 外描边
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.strokeStyle = '#181a22';
      ctx.lineWidth = lineW + 2;
      ctx.stroke();

      // 主轨道直线
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = lineW;
      ctx.stroke();

      // 方向箭头 (dependency -> dependent)
      const ux = dx / len;
      const uy = dy / len;
      const nx = -uy;
      const ny = ux;
      const step = Math.max(18, 22 * zoom);
      const arrLen = Math.max(2.5, 3.2 * zoom);
      const arrWing = Math.max(2.0, 2.5 * zoom);

      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = Math.max(1.1, 1.4 * zoom);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (let d = step * 0.7; d < len - step * 0.5; d += step) {
        const cx = p1.x + ux * d;
        const cy = p1.y + uy * d;
        ctx.beginPath();
        ctx.moveTo(cx - ux * arrLen + nx * arrWing, cy - uy * arrLen + ny * arrWing);
        ctx.lineTo(cx + ux * arrLen, cy + uy * arrLen);
        ctx.lineTo(cx - ux * arrLen - nx * arrWing, cy - uy * arrLen - ny * arrWing);
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  function drawGameFaithfulQuestNode(q, ch, defaultShape, isLink, linkOverride) {
    const qx = parseFloat((linkOverride ? linkOverride.x : q.x) || 0);
    const qy = parseFloat((linkOverride ? linkOverride.y : q.y) || 0);
    const pos = worldToScreen(qx, qy);

    const rawSize = linkOverride ? linkOverride.size : q.size;
    const sizeScale = parseFloat(rawSize || (ch.default_quest_size || 1.0));
    const nodeSize = BASE_QUEST_SIZE * sizeScale * zoom;
    const isSelected = !isLink && selectedQuestIds.has(q.id);
    const isHovered = isLink
      ? (hoveredQuestLink && hoveredQuestLink === linkOverride)
      : (hoveredQuest && hoveredQuest.id === q.id);

    const nid = normId(q.id);
    const completed = window.simMode && isQuestCompleted(nid);
    const depsComplete = areDependenciesComplete(q);
    const locked = window.simMode && !completed && !canStartQuest(q, ch);

    ctx.save();
    ctx.translate(pos.x, pos.y);
    ctx.imageSmoothingEnabled = false;

    const rawShape = (linkOverride ? linkOverride.shape : q.shape) || '';
    const shape = (rawShape || defaultShape || 'circle').toLowerCase();
    const half = nodeSize / 2;

    // 选中光环
    if (isSelected) {
      const haloR = nodeSize * 0.95;
      const grad = ctx.createRadialGradient(0, 0, nodeSize * 0.35, 0, 0, haloR);
      grad.addColorStop(0, 'rgba(255, 255, 255, 0.42)');
      grad.addColorStop(0.5, 'rgba(255, 255, 255, 0.18)');
      grad.addColorStop(1, 'rgba(255, 255, 255, 0.0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(0, 0, haloR, 0, Math.PI * 2);
      ctx.fill();
    }

    if (isHovered && !isSelected) {
      ctx.shadowColor = '#f5a623';
      ctx.shadowBlur = 12;
    }

    // shape === 'none' 不绘制形状边框底图 (QuestShape.shouldDraw)
    if (shape !== 'none') {
      const bgImg = getTexture(`/api/shape?shape=${shape}&type=background&_t=${APP_BUILD_ID}`, `shape:${shape}:background`);
      if (bgImg && bgImg.complete && bgImg.naturalWidth > 0) {
        drawMinecraftTexture(ctx, bgImg, -half, -half, nodeSize, nodeSize, false);
      } else {
        drawVectorShape(shape, nodeSize);
        ctx.fillStyle = completed ? 'rgba(40, 100, 48, 0.85)' : (locked ? '#1e2028' : '#262832');
        ctx.fill();
      }
    }
    ctx.shadowBlur = 0;

    // 节点中心图标
    const iconScale = parseFloat(q.icon_scale || 1.0);
    const iconSize = nodeSize * (2 / 3) * iconScale;
    const iconHalf = iconSize / 2;
    const iconUrl = getQuestIconSrc(q);
    const iconImg = iconUrl ? getTexture(iconUrl, `quest:${q.id}`) : null;

    if (locked) ctx.globalAlpha = 0.55;
    if (iconImg && iconImg.complete && iconImg.naturalWidth > 0) {
      drawMinecraftTexture(ctx, iconImg, -iconHalf, -iconHalf, iconSize, iconSize, true);
    } else {
      ctx.fillStyle = '#ffffff';
      ctx.font = `${Math.max(10, 11 * zoom)}px sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('📖', 0, 0);
    }
    ctx.globalAlpha = 1.0;

    // 外边框
    if (shape !== 'none') {
      const outlineImg = getTexture(`/api/shape?shape=${shape}&type=outline&_t=${APP_BUILD_ID}`, `shape:${shape}:outline`);
      if (outlineImg && outlineImg.complete && outlineImg.naturalWidth > 0) {
        drawMinecraftTexture(ctx, outlineImg, -half, -half, nodeSize, nodeSize, false);
      }
      drawVectorShape(shape, nodeSize);
      if (isSelected) {
        ctx.strokeStyle = '#ffd23f';
        ctx.lineWidth = 2.5 * zoom;
        ctx.stroke();
      } else if (completed) {
        ctx.strokeStyle = FTB_THEME.questCompleted;
        ctx.lineWidth = 2.2 * zoom;
        ctx.stroke();
      } else if (isHovered) {
        ctx.strokeStyle = '#f5a623';
        ctx.lineWidth = 2 * zoom;
        ctx.stroke();
      } else if (!(outlineImg && outlineImg.complete && outlineImg.naturalWidth > 0)) {
        ctx.strokeStyle = locked ? '#4a4e5c' : '#656c85';
        ctx.lineWidth = 1.8 * zoom;
        ctx.stroke();
      }
    }

    // 状态角标
    const badgeSize = Math.max(11, 14 * zoom);
    if (completed) {
      ctx.fillStyle = '#56FF56';
      ctx.font = `bold ${badgeSize}px sans-serif`;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'bottom';
      ctx.fillText('✓', half - 1, half - 1);
    } else if (locked && !q.hide_lock_icon) {
      const lockImg = getTexture('/api/texture?id=ftbquests:textures/gui/quest_locked.png', 'gui:locked');
      if (lockImg && lockImg.complete && lockImg.naturalWidth > 0) {
        drawMinecraftTexture(ctx, lockImg, half - badgeSize, half - badgeSize, badgeSize, badgeSize, false);
      }
    } else if (!window.simMode && (q.hide || q.invisible || q.hide_until_deps_complete || q.hide_until_deps_visible)) {
      const eyeImg = getTexture('/api/texture?id=ftbquests:textures/gui/hidden.png', 'gui:hidden');
      if (eyeImg && eyeImg.complete && eyeImg.naturalWidth > 0) {
        drawMinecraftTexture(ctx, eyeImg, -half, -half, badgeSize, badgeSize, false);
      }
    }

    // Quest Link 标记
    if (isLink && !window.simMode) {
      ctx.fillStyle = '#5c85ff';
      ctx.font = `bold ${Math.max(9, 11 * zoom)}px sans-serif`;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'bottom';
      ctx.fillText('🔗', -half + 1, half - 1);
    }

    // 节点标题
    if (zoom > 0.65 || isHovered || isSelected) {
      const titleText = stripColorCodes(q.title || '任务');
      ctx.font = `bold ${Math.max(10, 11 * zoom)}px sans-serif`;
      ctx.fillStyle = isSelected ? '#ffd23f' : (completed ? '#98ff98' : (isHovered ? '#f5a623' : '#e0e4f0'));
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.fillText(titleText, 0, half + (4 * zoom));
    }
    ctx.restore();
  }

  function drawQuestLinkNode(ql, ch, defaultShape) {
    const entry = window.globalQuestIndex.get(normId(ql.linked_quest));
    if (!entry) return;
    drawGameFaithfulQuestNode(entry.quest, ch, defaultShape, true, ql);
  }

  // ---------------------------------------------------------------------------
  // 7. 命中检测与任务集点击展开/折叠交互
  // ---------------------------------------------------------------------------
  function findClusterHitAtScreen(sx, sy) {
    const state = computeChapterLayoutState();
    // 1. 先检查折叠盒子（画在最上层）
    for (let i = state.clusters.length - 1; i >= 0; i--) {
      const c = state.clusters[i];
      if (!isClusterExpanded(c)) {
        const r = getClusterBoxScreenRect(c);
        if (sx >= r.x && sx <= r.x + r.w && sy >= r.y && sy <= r.y + r.h) {
          return { cluster: c, action: 'expand' };
        }
      }
    }
    // 2. 再检查展开框架的顶部标题条
    for (let i = state.clusters.length - 1; i >= 0; i--) {
      const c = state.clusters[i];
      if (isClusterExpanded(c)) {
        const r = getExpandedClusterFrameRect(c, state.chapter);
        const stripH = r.stripH || 24;
        if (sx >= r.x && sx <= r.x + r.w && sy >= r.y && sy <= r.y + stripH) {
          return { cluster: c, action: 'collapse' };
        }
      }
    }
    return null;
  }

  function findQuestLinkAtScreen(sx, sy) {
    const state = computeChapterLayoutState();
    for (let i = state.visibleLinks.length - 1; i >= 0; i--) {
      const ql = state.visibleLinks[i];
      const pos = worldToScreen(parseFloat(ql.x || 0), parseFloat(ql.y || 0));
      const r = (BASE_QUEST_SIZE * parseFloat(ql.size || 1.0) * zoom) / 2;
      if (Math.hypot(sx - pos.x, sy - pos.y) <= r) return ql;
    }
    return null;
  }

  // 覆写 findQuestAtScreen：尊重折叠与实机可见性
  window.findQuestAtScreen = function (sx, sy) {
    const state = computeChapterLayoutState();
    for (let i = state.visibleQuests.length - 1; i >= 0; i--) {
      const q = state.visibleQuests[i];
      const pos = worldToScreen(parseFloat(q.x || 0), parseFloat(q.y || 0));
      const r = (BASE_QUEST_SIZE * parseFloat(q.size || 1.0) * zoom) / 2;
      if (Math.hypot(sx - pos.x, sy - pos.y) <= r) return q;
    }
    return null;
  };

  // 捕获阶段监听点击：优先处理任务集展开/折叠、QuestLink 打开、实机模式点击
  container.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;

    // 1. 点击任务集折叠盒或展开标题条
    const hit = findClusterHitAtScreen(mx, my);
    if (hit) {
      e.stopImmediatePropagation();
      const cid = normId(hit.cluster.id);
      window.clusterExpandState.set(cid, hit.action === 'expand');
      render();
      return;
    }

    // 2. 点击 Quest Link
    const linkHit = findQuestLinkAtScreen(mx, my);
    if (linkHit) {
      e.stopImmediatePropagation();
      const entry = window.globalQuestIndex.get(normId(linkHit.linked_quest));
      if (entry) openQuestModal(entry.quest);
      return;
    }

    // 3. 实机模拟模式下：左键点击节点直接打开详情（Shift+点击快捷切换完成状态），左键空白拖拽平移画布
    if (window.simMode) {
      const q = findQuestAtScreen(mx, my);
      if (q) {
        e.stopImmediatePropagation();
        if (e.shiftKey) {
          window.toggleQuestCompletion(q.id);
        } else {
          openQuestModal(q);
        }
      } else {
        e.stopImmediatePropagation();
        isPanning = true;
        lastMousePos = { x: mx, y: my };
        container.classList.add('grabbing');
      }
    }
  }, true);

  window.addEventListener('mousemove', (e) => {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const hit = findClusterHitAtScreen(mx, my);
    const nextC = hit ? hit.cluster : null;
    const nextL = findQuestLinkAtScreen(mx, my);
    if (nextC !== hoveredCluster || nextL !== hoveredQuestLink) {
      hoveredCluster = nextC;
      hoveredQuestLink = nextL;
      container.style.cursor = (nextC || nextL) ? 'pointer' : '';
      render();
    }
  });

  // ---------------------------------------------------------------------------
  // 8. 侧边栏升级（按 order_index 排序 + 前置锁定 + 全局任务/任务集搜索）
  // ---------------------------------------------------------------------------
  window.renderSidebar = function () {
    const containerEl = document.getElementById('chapter-list-container');
    if (!containerEl) return;
    containerEl.innerHTML = '';

    const searchInput = document.getElementById('chapter-search');
    const searchKw = (searchInput ? searchInput.value : '').trim().toLowerCase();
    const activeGroup = document.getElementById('group-filter') ? document.getElementById('group-filter').value : 'all';

    // 若有搜索关键词，优先展示「全局任务 & 任务集直达结果」
    if (searchKw.length >= 1) {
      const hits = [];
      for (const [chKey, ch] of Object.entries(allData.chapters || {})) {
        const clusters = getChapterClusters(chKey);
        for (const c of clusters) {
          if (stripColorCodes(c.title || '').toLowerCase().includes(searchKw)) {
            hits.push({ kind: 'cluster', chKey, chTitle: ch.title || chKey, cluster: c });
          }
        }
        for (const q of (ch.quests || [])) {
          const t = stripColorCodes(q.title || '').toLowerCase();
          const sub = stripColorCodes(q.subtitle || '').toLowerCase();
          const desc = (Array.isArray(q.description) ? q.description.join(' ') : String(q.description || '')).toLowerCase();
          if (t.includes(searchKw) || sub.includes(searchKw) || desc.includes(searchKw) || normId(q.id).toLowerCase().includes(searchKw)) {
            hits.push({ kind: 'quest', chKey, chTitle: ch.title || chKey, quest: q });
          }
          if (hits.length >= 25) break;
        }
        if (hits.length >= 25) break;
      }

      if (hits.length > 0) {
        const hdr = document.createElement('div');
        hdr.className = 'group-title';
        hdr.innerHTML = `<span>🔍 匹配任务 / 任务集 (${hits.length})</span>`;
        containerEl.appendChild(hdr);

        hits.forEach(h => {
          const item = document.createElement('div');
          item.className = 'chapter-item';
          if (h.kind === 'cluster') {
            item.innerHTML = `<span class="name">📦 ${stripColorCodes(h.cluster.title)}</span><span class="count">${stripColorCodes(h.chTitle)}</span>`;
            item.onclick = () => {
              selectChapter(h.chKey);
              window.clusterExpandState.set(normId(h.cluster.id), true);
              panToWorld(parseFloat(h.cluster.x || 0), parseFloat(h.cluster.y || 0));
            };
          } else {
            item.innerHTML = `<span class="name">${stripColorCodes(h.quest.title || h.quest.id)}</span><span class="count">${stripColorCodes(h.chTitle)}</span>`;
            item.onclick = () => jumpToQuestGlobal(h.quest.id, true);
          }
          containerEl.appendChild(item);
        });
      }
    }

    // 按原生分组 + order_index 渲染章节列表
    const groupsMap = {};
    const groupOrder = [];
    (allData.groups || []).forEach(g => {
      groupsMap[g.id] = { title: g.title || '未命名分组', chapters: [] };
      groupOrder.push(g.id);
    });
    groupsMap['__ungrouped'] = { title: '未分组章节', chapters: [] };
    groupOrder.push('__ungrouped');

    Object.entries(allData.chapters || {}).forEach(([key, ch]) => {
      const gid = (ch.group && groupsMap[ch.group]) ? ch.group : '__ungrouped';
      groupsMap[gid].chapters.push({ key, ch });
    });

    groupOrder.forEach(gid => {
      if (activeGroup !== 'all' && activeGroup !== gid) return;
      const grp = groupsMap[gid];
      if (!grp || !grp.chapters.length) return;

      grp.chapters.sort((a, b) => (parseInt(a.ch.order_index || 0, 10) - parseInt(b.ch.order_index || 0, 10)));
      const filtered = grp.chapters.filter(({ key, ch }) => {
        if (!searchKw) return true;
        return stripColorCodes(ch.title || key).toLowerCase().includes(searchKw) || key.toLowerCase().includes(searchKw);
      });
      if (!filtered.length) return;

      const gTitle = document.createElement('div');
      gTitle.className = 'group-title';
      gTitle.innerHTML = `<span>${stripColorCodes(grp.title)}</span><span>${filtered.length}</span>`;
      containerEl.appendChild(gTitle);

      filtered.forEach(({ key, ch }) => {
        const unlocked = isChapterUnlocked(key);
        const ed = getChapterEditor(key);
        const hasPrereq = Array.isArray(ed.prerequisites) && ed.prerequisites.length > 0;
        const clustersCount = getChapterClusters(key).length;

        const el = document.createElement('div');
        el.className = 'chapter-item' + (key === currentChapterKey ? ' active' : '');
        if (!unlocked) {
          el.style.opacity = '0.45';
          el.title = '章节前置任务尚未完成：' + ed.prerequisites.map(pid => {
            const e = window.globalQuestIndex.get(normId(pid));
            return e ? stripColorCodes(e.quest.title || pid) : pid;
          }).join('、');
        }

        const lockBadge = !unlocked ? '🔒 ' : (hasPrereq && !window.simMode ? '🔐 ' : '');
        const clusterBadge = clustersCount > 0 ? `<span title="含 ${clustersCount} 个任务集" style="color:#85a5ff;font-size:10px;margin-right:4px;">📦${clustersCount}</span>` : '';
        el.innerHTML = `
          <span class="name">${lockBadge}${stripColorCodes(ch.title || key)}</span>
          <span class="count">${clusterBadge}${(ch.quests || []).length}</span>
        `;
        el.onclick = () => {
          if (!unlocked && window.simMode) {
            showToast('🔒 该章节尚未解锁：请先完成前置任务（或切换「作者全览」查看）');
            return;
          }
          selectChapter(key);
        };
        containerEl.appendChild(el);
      });
    });
  };

  function panToWorld(wx, wy) {
    panX = -wx * GRID_SPACING * zoom;
    panY = -wy * GRID_SPACING * zoom;
    render();
  }

  window.jumpToQuestGlobal = function (questId, openModalAfter = false) {
    const entry = window.globalQuestIndex.get(normId(questId));
    if (!entry) {
      showToast(`未找到任务 ID: ${questId}`);
      return;
    }
    if (entry.chapterKey !== currentChapterKey) {
      selectChapter(entry.chapterKey);
    }
    // 如果该任务在某个折叠任务集里，自动展开该任务集
    const nid = normId(questId);
    for (const c of getChapterClusters(entry.chapterKey)) {
      if ((c.members || []).some(m => normId(m) === nid)) {
        window.clusterExpandState.set(normId(c.id), true);
      }
    }
    panToQuest(entry.quest);
    if (openModalAfter) openQuestModal(entry.quest);
  };

  // ---------------------------------------------------------------------------
  // 9. 富文本渲染引擎 (严格对齐 FTB Library TextComponentParser + Quest Clusters 表格)
  // ---------------------------------------------------------------------------
  const MC_COLOR_MAP = {
    '0': '#000000', '1': '#0000AA', '2': '#00AA00', '3': '#00AAAA',
    '4': '#AA0000', '5': '#AA00AA', '6': '#FFAA00', '7': '#AAAAAA',
    '8': '#555555', '9': '#5555FF', 'a': '#55FF55', 'b': '#55FFFF',
    'c': '#FF5555', 'd': '#FF55FF', 'e': '#FFFF55', 'f': '#FFFFFF',
  };

  function escapeHtml(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function renderDescriptionTable(payload) {
    const qc = getQCData();
    const tbl = qc.description_tables && qc.description_tables[payload];
    if (!tbl) return `<div style="font-size:11px;color:#8c92a5;">[Quest Clusters 表格数据]</div>`;
    const rows = tbl.rows || tbl.cells || [];
    if (!Array.isArray(rows) || !rows.length) return '';
    let html = '<table style="width:100%;border-collapse:collapse;margin:8px 0;font-size:12px;">';
    rows.forEach((row, rIdx) => {
      html += '<tr>';
      (Array.isArray(row) ? row : []).forEach(cell => {
        const tag = rIdx === 0 ? 'th' : 'td';
        const bg = rIdx === 0 ? 'background:#1f2330;font-weight:700;' : 'background:#161820;';
        const text = typeof cell === 'object' && cell !== null ? (cell.text || cell.value || '') : String(cell);
        html += `<${tag} style="border:1px solid #323747;padding:5px 8px;${bg}">${formatMinecraftInline(text)}</${tag}>`;
      });
      html += '</tr>';
    });
    html += '</table>';
    return html;
  }

  function formatMinecraftInline(raw) {
    if (!raw) return '';
    const str = String(raw);
    let out = '';
    let color = null;
    let bold = false, italic = false, underline = false, strike = false;
    let spanOpen = false;

    function reopenSpan() {
      if (spanOpen) { out += '</span>'; spanOpen = false; }
      const styles = [];
      if (color) styles.push(`color:${color}`);
      if (bold) styles.push('font-weight:700');
      if (italic) styles.push('font-style:italic');
      const dec = [];
      if (underline) dec.push('underline');
      if (strike) dec.push('line-through');
      if (dec.length) styles.push(`text-decoration:${dec.join(' ')}`);
      if (styles.length) {
        out += `<span style="${styles.join(';')}">`;
        spanOpen = true;
      }
    }

    let i = 0;
    while (i < str.length) {
      const ch = str[i];
      // 转义 \& 或 \§
      if (ch === '\\' && i + 1 < str.length && (str[i + 1] === '&' || str[i + 1] === '§')) {
        out += escapeHtml(str[i + 1]);
        i += 2;
        continue;
      }
      if ((ch === '&' || ch === '§') && i + 1 < str.length) {
        // 十六进制颜色 &#RRGGBB
        if (str[i + 1] === '#' && i + 8 <= str.length && /^[0-9a-fA-F]{6}$/.test(str.slice(i + 2, i + 8))) {
          color = '#' + str.slice(i + 2, i + 8);
          bold = italic = underline = strike = false;
          reopenSpan();
          i += 8;
          continue;
        }
        const code = str[i + 1].toLowerCase();
        if (MC_COLOR_MAP[code]) {
          color = MC_COLOR_MAP[code];
          bold = italic = underline = strike = false;
          reopenSpan();
          i += 2;
          continue;
        }
        if (code === 'l') { bold = true; reopenSpan(); i += 2; continue; }
        if (code === 'o') { italic = true; reopenSpan(); i += 2; continue; }
        if (code === 'n') { underline = true; reopenSpan(); i += 2; continue; }
        if (code === 'm') { strike = true; reopenSpan(); i += 2; continue; }
        if (code === 'k') { i += 2; continue; }
        if (code === 'r') { color = null; bold = italic = underline = strike = false; reopenSpan(); i += 2; continue; }
      }
      out += escapeHtml(ch);
      i++;
    }
    if (spanOpen) out += '</span>';
    return out;
  }

  window.formatMinecraftText = function (text) {
    if (!text) return '';
    const lines = String(text).split('\n');
    return lines.map(line => {
      const trimmed = line.trim();
      // 1. Quest Clusters 表格 {quest_enhance_table:...}
      const tblMatch = trimmed.match(/^\{quest_enhance_table:([A-Za-z0-9_\-]+)\}$/);
      if (tblMatch) return renderDescriptionTable(tblMatch[1]);

      // 2. FTB Quests 内嵌图片 {image:... width:... height:... align:...}
      if (trimmed.startsWith('{image:') && trimmed.endsWith('}')) {
        const inner = trimmed.slice(1, -1);
        const imgM = inner.match(/image:([^\s}]+)/);
        const wM = inner.match(/width:(\d+)/);
        const hM = inner.match(/height:(\d+)/);
        const alignM = inner.match(/align:([^\s}]+)/);
        if (imgM) {
          const src = getTextureSrc(imgM[1]);
          const w = wM ? `${wM[1]}px` : '120px';
          const h = hM ? `${hM[1]}px` : 'auto';
          const align = alignM ? alignM[1] : 'center';
          const ta = align === 'left' || align === '0' ? 'left' : (align === 'right' || align === '2' ? 'right' : 'center');
          return `<div style="text-align:${ta};margin:6px 0;"><img src="${src}" style="max-width:100%;width:${w};height:${h};image-rendering:pixelated;border-radius:4px;" onerror="this.style.display='none'"></div>`;
        }
      }

      // 3. 链接解析：{open_url:... text:...} 与 Markdown [text](change_page:ID / #ID / https://...)
      let processed = line;
      const placeholders = [];
      processed = processed.replace(/\{open_url:([^\s}]+)\s+text:([^}]+)\}/g, (_, url, label) => {
        const idx = placeholders.length;
        placeholders.push(`<a href="${escapeHtml(url)}" target="_blank" rel="noopener" style="color:#58a6ff;text-decoration:underline;">${formatMinecraftInline(label)}</a>`);
        return `\u0000LINK${idx}\u0000`;
      });
      processed = processed.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, target) => {
        const idx = placeholders.length;
        const t = target.trim();
        if (t.startsWith('change_page:') || t.startsWith('#')) {
          const targetId = t.replace(/^change_page:/, '').replace(/^#/, '').trim();
          placeholders.push(`<a href="javascript:void(0)" onclick="jumpToQuestGlobal('${escapeHtml(targetId)}', true)" style="color:#58a6ff;text-decoration:underline;cursor:pointer;">${formatMinecraftInline(label)}</a>`);
        } else if (/^https?:\/\//i.test(t)) {
          placeholders.push(`<a href="${escapeHtml(t)}" target="_blank" rel="noopener" style="color:#58a6ff;text-decoration:underline;">${formatMinecraftInline(label)}</a>`);
        } else {
          return `[${label}](${target})`;
        }
        return `\u0000LINK${idx}\u0000`;
      });

      let html = formatMinecraftInline(processed);
      html = html.replace(/\u0000LINK(\d+)\u0000/g, (_, idx) => placeholders[parseInt(idx, 10)] || '');
      return html;
    }).join('<br/>');
  };

  window.stripColorCodes = function (text) {
    if (!text) return '';
    return String(text).replace(/[&§](#[0-9a-fA-F]{6}|[0-9a-fk-or])/gi, '');
  };

  // ---------------------------------------------------------------------------
  // 10. 任务详情弹窗升级（离线图标修复、跨章依赖跳转、Quest Clusters 计分/限制/模拟开关）
  // ---------------------------------------------------------------------------
  window.openQuestModal = function (q) {
    const nid = normId(q.id);
    const entry = window.globalQuestIndex.get(nid);
    const ch = entry ? entry.chapter : (allData.chapters && allData.chapters[currentChapterKey]);
    const chKey = entry ? entry.chapterKey : currentChapterKey;

    const iconSrc = getQuestIconSrc(q);
    const iconImgHtml = iconSrc
      ? `<img src="${iconSrc}" style="width:28px;height:28px;image-rendering:pixelated;vertical-align:middle;margin-right:8px;" onerror="this.style.display='none'">`
      : '';

    const completed = isQuestCompleted(nid);
    const locked = window.simMode && !completed && !canStartQuest(q, ch);
    const simBtnHtml = window.simMode
      ? `<button class="btn ${completed ? 'success' : 'primary'}" style="margin-left:12px;padding:4px 10px;font-size:12px;" onclick="toggleQuestCompletion('${nid}')">${completed ? '✅ 已完成（点击取消）' : (locked ? '🔒 强制标记完成' : '☑️ 标记为已完成')}</button>`
      : '';

    document.getElementById('modal-title').innerHTML = `${iconImgHtml}<span>${formatMinecraftText(q.title || '任务详情')}</span>${simBtnHtml}`;

    // 副标题 + Quest Clusters 标签（所属任务集、计分、个人进度/限次）
    const badges = [];
    const qc = getQCData();
    for (const c of getChapterClusters(chKey)) {
      if ((c.members || []).some(m => normId(m) === nid)) {
        badges.push(`<span style="background:#26304a;color:#85a5ff;padding:2px 7px;border-radius:4px;font-size:11px;">📦 任务集: ${stripColorCodes(c.title)}</span>`);
      }
    }
    const scEntry = ((qc.scoring && qc.scoring.quests) || []).find(x => normId(x.quest) === nid);
    if (scEntry) {
      badges.push(`<span style="background:#3a2c14;color:#ffd23f;padding:2px 7px;border-radius:4px;font-size:11px;">🏆 +${scEntry.score || 0} 分</span>`);
    }
    const lim = qc.limits || {};
    if ((lim.personal || []).some(x => normId(x) === nid)) {
      badges.push(`<span style="background:#3a1d28;color:#ff85c0;padding:2px 7px;border-radius:4px;font-size:11px;">👤 个人独立进度</span>`);
    }
    if (lim.quests && lim.quests[nid]) {
      badges.push(`<span style="background:#232836;color:#d3adf7;padding:2px 7px;border-radius:4px;font-size:11px;">🔁 最多完成 ${lim.quests[nid]} 次</span>`);
    }
    if (lim.batch && lim.batch[nid]) {
      badges.push(`<span style="background:#232836;color:#87e8de;padding:2px 7px;border-radius:4px;font-size:11px;">📦 批量提交上限 ${lim.batch[nid]}</span>`);
    }

    const subHtml = formatMinecraftText(q.subtitle || '');
    const badgesHtml = badges.length ? `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;">${badges.join('')}</div>` : '';
    const scoreNodeHtml = (scEntry && scEntry.node) ? `<div style="margin-top:6px;font-size:12px;color:#d9d9d9;">📜 里程碑记录: ${formatMinecraftText(scEntry.node)}</div>` : '';
    document.getElementById('modal-subtitle').innerHTML = `${subHtml}${badgesHtml}${scoreNodeHtml}`;

    // 多页说明 {@pagebreak} + hide_text_until_complete 实机规则
    const hideText = window.simMode && q.hide_text_until_complete && !completed;
    if (hideText) {
      currentDescPages = ['&8[该任务启用了 hide_text_until_complete，完成后解锁描述正文]'];
    } else {
      const lines = Array.isArray(q.description) ? q.description : [String(q.description || '暂无描述')];
      const pages = [];
      let cur = [];
      for (const ln of lines) {
        if (String(ln).trim() === '{@pagebreak}') {
          pages.push(cur.join('\n').trim());
          cur = [];
        } else {
          cur.push(ln);
        }
      }
      pages.push(cur.join('\n').trim());
      currentDescPages = pages.filter(p => p.length > 0);
      if (!currentDescPages.length) currentDescPages = ['暂无描述'];
    }
    currentDescPageIndex = 0;
    updateDescPage();

    // 任务目标 (含 quest_clusters:cluster 专属渲染 + dict item 支持)
    const tasksEl = document.getElementById('modal-tasks');
    tasksEl.innerHTML = '';
    const tasks = q.tasks || [];
    if (!tasks.length) tasksEl.innerHTML = '<span style="font-size:12px;color:#777;">无具体目标</span>';
    tasks.forEach(t => {
      const pill = document.createElement('div');
      pill.className = 'item-pill';
      const typeStr = t.type || 'item';
      if (typeStr === 'quest_clusters:cluster') {
        const info = evaluateClusterTask(t, nid);
        pill.innerHTML = `
          <div class="info" style="display:flex;align-items:center;gap:6px;">
            <span class="badge" style="background:#26304a;color:#85a5ff;">任务集目标</span>
            <span>完成任务集「${stripColorCodes(info.title)}」</span>
          </div>
          <b>${window.simMode ? `${info.completed} / ${info.required}` : `需 ${info.required} 项`}</b>
        `;
      } else {
        const itemId = typeof t.item === 'object' && t.item ? (t.item.id || '') : (t.item || '');
        const titleStr = t.title || itemId || t.advancement || t.entity || t.dimension || t.stage || t.block || '完成任务';
        const imgSrc = itemId ? getTextureSrc(itemId) : '';
        const itemImgHtml = imgSrc ? `<img src="${imgSrc}" style="width:20px;height:20px;image-rendering:pixelated;margin-right:6px;" onerror="this.style.display='none'">` : '';
        pill.innerHTML = `
          <div class="info" style="display:flex;align-items:center;">
            ${itemImgHtml}
            <span class="badge">${typeStr}</span>
            <span>${formatMinecraftText(titleStr)}</span>
          </div>
          ${t.count ? `<b>x${t.count}</b>` : ''}
        `;
      }
      tasksEl.appendChild(pill);
    });

    // 通关奖励
    const rewardsEl = document.getElementById('modal-rewards');
    rewardsEl.innerHTML = '';
    const rewards = q.rewards || [];
    if (!rewards.length) rewardsEl.innerHTML = '<span style="font-size:12px;color:#777;">无奖励</span>';
    rewards.forEach(r => {
      const pill = document.createElement('div');
      pill.className = 'item-pill';
      const typeStr = r.type || 'item';
      const hasTable = r.table_id != null || r._table_hex || ['choice', 'random', 'loot'].includes(r.type);
      const tableKey = r._table_hex || (r.table_id ? String(r.table_id) : '');
      const tableTitle = r._table_title || (allData.reward_tables && tableKey && allData.reward_tables[tableKey] ? allData.reward_tables[tableKey].title : '') || r.title || '奖励表';
      const tableIcon = r._table_icon || (allData.reward_tables && tableKey && allData.reward_tables[tableKey] ? allData.reward_tables[tableKey].icon : '') || r.icon || r.item || 'ftbquests:loot_crate';
      const itemId = typeof r.item === 'object' && r.item ? (r.item.id || '') : (r.item || '');
      const iconSrc = itemId ? getTextureSrc(itemId) : (hasTable ? getTextureSrc(tableIcon) : (r.icon ? getTextureSrc(r.icon) : ''));
      const itemImgHtml = iconSrc ? `<img src="${iconSrc}" style="width:20px;height:20px;image-rendering:pixelated;margin-right:6px;" onerror="this.style.display='none'">` : '';

      let typeBadgeColor = '#523b18', typeBadgeText = '#ffbe5c', typeLabel = typeStr;
      if (r.type === 'choice') { typeBadgeColor = '#1d39c4'; typeBadgeText = '#85a5ff'; typeLabel = '自选奖励'; }
      else if (r.type === 'random') { typeBadgeColor = '#722ed1'; typeBadgeText = '#d3adf7'; typeLabel = '随机抽取'; }
      else if (r.type === 'loot') { typeBadgeColor = '#d48806'; typeBadgeText = '#ffe58f'; typeLabel = '战利品箱'; }

      const actionBtnHtml = (hasTable && tableKey)
        ? `<button class="btn" style="padding:2px 8px;font-size:11px;margin-left:8px;background:#283046;border-color:#4068ff;color:#adc6ff;" onclick="event.stopPropagation(); openRewardTablesModal('${tableKey}')">🔍 查看奖池</button>`
        : '';
      const titleDisplay = hasTable ? `[奖励表] ${tableTitle}` : (r.title || itemId || (r.xp ? `${r.xp} XP` : (r.command || '奖励物品')));

      pill.innerHTML = `
        <div class="info" style="display:flex;align-items:center;flex:1;min-width:0;">
          ${itemImgHtml}
          <span class="badge" style="background:${typeBadgeColor};color:${typeBadgeText};margin-right:6px;">${typeLabel}</span>
          <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${formatMinecraftText(titleDisplay)}</span>
        </div>
        <div style="display:flex;align-items:center;">
          ${r.count ? `<b style="margin-right:6px;">x${r.count}</b>` : ''}
          ${actionBtnHtml}
        </div>
      `;
      rewardsEl.appendChild(pill);
    });

    // 跨章前置依赖跳转
    const depsEl = document.getElementById('modal-dependencies');
    depsEl.innerHTML = '';
    const deps = q.dependencies || [];
    if (!deps.length) {
      depsEl.innerHTML = '<span style="font-size:12px;color:#777;">无前置依赖</span>';
    } else {
      const reqMode = q.min_required_dependencies > 0
        ? `需完成至少 ${q.min_required_dependencies} 项`
        : (q.dependency_requirement === 'one_completed' ? '满足任意 1 项即可 (one_completed)' : '需全部完成 (all_completed)');
      const hint = document.createElement('div');
      hint.style.cssText = 'font-size:11px;color:#8c92a5;margin-bottom:4px;';
      hint.textContent = `解锁条件：${reqMode}`;
      depsEl.appendChild(hint);

      deps.forEach(depId => {
        const depEntry = window.globalQuestIndex.get(normId(depId));
        const pill = document.createElement('div');
        pill.className = 'item-pill';
        pill.style.cursor = 'pointer';
        const doneMark = window.simMode ? (isQuestCompleted(depId) ? '✅ ' : '⏳ ') : '🔗 ';
        const chTag = (depEntry && depEntry.chapterKey !== chKey) ? ` <span style="color:#8c92a5;font-size:11px;">[${stripColorCodes(depEntry.chapter.title || depEntry.chapterKey)}]</span>` : '';
        pill.innerHTML = `<span>${doneMark}${depEntry ? formatMinecraftText(depEntry.quest.title || depId) : depId}${chTag}</span>`;
        pill.onclick = () => jumpToQuestGlobal(depId, true);
        depsEl.appendChild(pill);
      });
    }

    document.getElementById('modal-overlay').classList.add('open');
  };

  // ---------------------------------------------------------------------------
  // 11. Quest Clusters 计分与结算预览弹窗 (scoring.snbt)
  // ---------------------------------------------------------------------------
  window.openScoringModal = function () {
    const qc = getQCData();
    const sc = qc.scoring || {};
    const entries = sc.quests || [];
    const settlement = sc.settlement || {};

    let overlay = document.getElementById('scoring-modal-overlay');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'scoring-modal-overlay';
      overlay.style.cssText = 'display:none;position:fixed;inset:0;background:rgba(0,0,0,0.75);backdrop-filter:blur(5px);z-index:170;justify-content:center;align-items:center;';
      overlay.onclick = (e) => { if (e.target === overlay) overlay.style.display = 'none'; };
      document.body.appendChild(overlay);
    }

    const maxScore = entries.reduce((acc, e) => acc + parseInt(e.score || 0, 10), 0);
    const curScore = window.simMode
      ? entries.reduce((acc, e) => acc + (isQuestCompleted(e.quest) ? parseInt(e.score || 0, 10) : 0), 0)
      : maxScore;
    const pct = maxScore > 0 ? Math.round((curScore / maxScore) * 100) : 0;

    // 按 settlement.ranks 计算评级
    let rankLabel = '未评级';
    const ranks = (settlement.ranks || []).map(r => {
      const m = String(r).match(/^(\d+)=(.+)$/);
      return m ? { min: parseInt(m[1], 10), label: m[2].split('|')[0] } : null;
    }).filter(Boolean).sort((a, b) => b.min - a.min);
    for (const rk of ranks) {
      if (pct >= rk.min) { rankLabel = rk.label; break; }
    }

    const introHtml = (settlement.intro || []).map(l => `<div>${formatMinecraftText(l)}</div>`).join('');
    const outroHtml = (settlement.outro || []).map(l => `<div>${formatMinecraftText(l)}</div>`).join('');
    const listHtml = entries.map(e => {
      const done = !window.simMode || isQuestCompleted(e.quest);
      const qEntry = window.globalQuestIndex.get(normId(e.quest));
      const qTitle = qEntry ? stripColorCodes(qEntry.quest.title || e.quest) : e.quest;
      return `
        <div class="item-pill" style="cursor:pointer;opacity:${done ? '1' : '0.45'};" onclick="document.getElementById('scoring-modal-overlay').style.display='none'; jumpToQuestGlobal('${normId(e.quest)}', true);">
          <div style="flex:1;min-width:0;">
            <div style="font-size:12px;">${done ? '✅' : '⬜'} ${formatMinecraftText(e.node || qTitle)}</div>
            <div style="font-size:11px;color:#8c92a5;margin-top:2px;">任务: ${escapeHtml(qTitle)} ${e.opens_settlement ? '· 🎬 触发结算页' : ''}</div>
          </div>
          <b style="color:#ffd23f;margin-left:10px;">+${e.score || 0}</b>
        </div>
      `;
    }).join('');

    overlay.innerHTML = `
      <div class="quest-modal" style="width:680px;max-height:82vh;" onclick="event.stopPropagation()">
        <div class="modal-header">
          <div class="title-area">
            <h3>🏆 ${formatMinecraftText(settlement.title || 'Quest Clusters 计分与旅程结算')}</h3>
            <div class="sub">当前评级: ${formatMinecraftText(rankLabel)} · 得分 ${curScore} / ${maxScore} (${pct}%)</div>
          </div>
          <button class="modal-close" onclick="document.getElementById('scoring-modal-overlay').style.display='none'">&times;</button>
        </div>
        <div class="modal-body" style="gap:12px;">
          ${introHtml ? `<div class="desc-box" style="font-size:12px;">${introHtml}</div>` : ''}
          <div class="section-title">计分里程碑 (${entries.length} 项)</div>
          <div class="item-list">${listHtml || '<span style="color:#777;font-size:12px;">未配置 scoring.snbt</span>'}</div>
          ${outroHtml ? `<div style="text-align:right;font-size:12px;color:#8c92a5;">${outroHtml}</div>` : ''}
        </div>
      </div>
    `;
    overlay.style.display = 'flex';
  };

  // ---------------------------------------------------------------------------
  // 12. 统一初始化钩子（兼容在线服务模式与离线导出模式）
  // ---------------------------------------------------------------------------
  const origLoadAllData = window.loadAllData;
  window.loadAllData = async function () {
    if (window.IS_OFFLINE_EXPORT && window.EMBEDDED_QUEST_DATA) {
      allData = window.EMBEDDED_QUEST_DATA;
      loadSimProgress();
      window.rebuildGlobalIndexes();
      updateModeUI();
      updatePackDisplay();
      populateGroupFilter();
      renderSidebar();
      const keys = Object.keys(allData.chapters || {});
      keys.sort((a, b) => (parseInt(allData.chapters[a].order_index || 0, 10) - parseInt(allData.chapters[b].order_index || 0, 10)));
      const firstValid = keys.find(k => isChapterUnlocked(k) && (allData.chapters[k].quests || []).length > 0) || keys[0];
      if (firstValid) selectChapter(firstValid);
      showToast(`已离线载入任务书与 Quest Clusters（共内嵌 ${Object.keys(window.EMBEDDED_TEXTURES || {}).length} 个真实材质）`);
      return;
    }

    await origLoadAllData();
    loadSimProgress();
    window.rebuildGlobalIndexes();
    updateModeUI();
    renderSidebar();
    render();
  };
})();
