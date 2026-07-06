<script setup>
const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;
</script>

<template>
<div class="app-root">
    
    <!-- Sidebar History -->
    <aside id="sidebar" class="vs-side" style="width: 244px; flex-shrink: 0;">
        <div class="brand-row">
            <div class="vs-mark" id="btn-brand-home">
                <img :src="appIconUrl" alt="" class="vs-app-icon" />
            </div>
            <div class="vs-wordmark" id="btn-wordmark-home">vidsight<span class="dot">.</span><span class="frag">lib</span></div>
        </div>

        <div style="padding: 12px 12px 0;">
            <button class="vs-btn primary" id="btn-sidebar-new" style="width: 100%; justify-content: center;">
                <span class="material-symbols-outlined mi-sm">add</span>
                新建解析
            </button>
        </div>

        <div class="scroll">
            <div class="group-label">
                <span>浏览历史</span>
                <span class="ct" id="history-count">0</span>
            </div>
            <div id="history-list"></div>
        </div>

        <div style="padding: 10px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; gap: 10px; flex-shrink: 0;">
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-lib" type="button" aria-label="内容库" data-tip="内容库"><span class="material-symbols-outlined mi-md">video_library</span></button>
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-settings" type="button" aria-label="设置" data-tip="设置"><span class="material-symbols-outlined mi-md">settings</span></button>
            <div style="flex: 1;"></div>
            <div class="vs-mono" style="font-size: 10px; color: var(--fg-disabled);">V2.4.2</div>
            </div>
            </aside>

    <!-- Main Screens Container -->
    <div id="screens" style="flex: 1; min-width: 0; display: flex; flex-direction: column;">
        
        <!-- HOME SCREEN -->
        <section id="screen-home" class="vs-home vs-screen">
            <div class="inner">
                <span class="vs-eyebrow">新建解析</span>
                <h1>把任意视频，<br />变成可检索的知识。</h1>
                <p class="lead">粘贴 B站 / YouTube / 抖音 / 小红书 链接，或上传本地文件。vidsight 会转写、分段，并生成可追问的结构化总结。</p>

                <div class="vs-url-lg" id="home-url-box">
                    <span class="pfx" id="home-url-pfx">▸</span>
                    <input id="home-url-input" type="text" placeholder="https://www.bilibili.com/video/…" spellcheck="false" />
                    <button class="vs-btn primary lg" id="btn-home-parse">
                        解析
                        <span class="material-symbols-outlined mi-sm" style="margin-left: 4px;">arrow_forward</span>
                    </button>
                </div>

                <div class="vs-srcrow">
                    <span class="vs-eyebrow" style="font-size: 9.5px;">来源</span>
                    <button class="vs-srcchip" data-url="https://www.bilibili.com/video/BV1xK4y1A7Wz">B站</button>
                    <button class="vs-srcchip" data-url="https://youtu.be/8x3aT4xfH0w">YouTube</button>
                    <button class="vs-srcchip" data-url="https://www.tiktok.com/@vidsight/video/12345">抖音</button>
                    <button class="vs-srcchip" data-url="https://www.xiaohongshu.com/explore/12345">小红书</button>
                </div>

                <div class="vs-drop" id="home-drop-zone">
                    <span class="material-symbols-outlined mi-md" style="color: var(--fg-muted);">upload</span>
                    <span id="drop-text">拖拽本地视频 / 音频文件到此，或点击选择 · 支持 mp4 / mov / mp3</span>
                    <input type="file" id="local-file-input" class="hidden" accept="video/*,audio/*" />
                </div>

                <div class="vs-recent">
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <span class="vs-eyebrow">最近解析</span>
                        <span class="vs-mono" id="recent-count-label" style="font-size: 10px; color: var(--fg-subtle); marginLeft: auto;">...</span>
                    </div>
                    <div class="grid" id="recent-grid"></div>
                </div>
            </div>
        </section>

        <!-- LIBRARY SCREEN -->
        <section id="screen-library" class="vs-screen hidden" style="flex-direction: column; padding: 24px 32px;">
            <div class="lib-header">
                <div>
                    <span class="vs-eyebrow">内容库</span>
                    <h1 style="font-size: 24px; font-weight: 600; margin-top: 4px;">管理你的视频知识。</h1>
                </div>
                <div style="display: flex; gap: 8px;">
                    <button class="vs-btn" id="btn-lib-batch-toggle">
                        <span class="material-symbols-outlined mi-sm">checklist</span>
                        批量管理
                    </button>
                    <button class="vs-btn danger hidden" id="btn-lib-batch-delete">
                        <span class="material-symbols-outlined mi-sm">delete</span>
                        删除选中 (<span id="lib-selected-count">0</span>)
                    </button>
                    <button class="vs-btn danger ghost" id="btn-lib-clear-all">
                        清空记录
                    </button>
                </div>
            </div>

            <div class="lib-filters">
                <div class="lib-search-wrapper">
                    <span class="material-symbols-outlined lib-search-icon">search</span>
                    <input id="lib-search-input" type="text" class="vs-url" style="width: 100%; padding: 10px 12px 10px 40px;" placeholder="搜索标题、作者、描述或摘要关键词..." />
                </div>
                <select id="lib-filter-platform" class="vs-url lib-select">
                    <option value="">所有平台</option>
                    <option value="bilibili">B站</option>
                    <option value="douyin">抖音</option>
                    <option value="xiaohongshu">小红书</option>
                    <option value="twitter">X / Twitter</option>
                    <option value="zhihu">知乎</option>
                    <option value="weixin">微信</option>
                    <option value="asr">本地转写</option>
                </select>
                <select id="lib-filter-date" class="vs-url lib-select">
                    <option value="">所有时间</option>
                    <option value="today">今天</option>
                    <option value="3days">最近 3 天</option>
                    <option value="7days">最近一周</option>
                    <option value="30days">最近一月</option>
                </select>
            </div>

            <div id="lib-grid" class="vs-recent-grid" style="flex: 1; overflow-y: auto; padding-bottom: 20px;">
                <!-- Records will be rendered here -->
            </div>
            
            <div id="lib-empty" class="hidden" style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: var(--fg-muted);">
                <span class="material-symbols-outlined" style="font-size: 48px; margin-bottom: 12px; opacity: 0.3;">inventory_2</span>
                <p>没有找到匹配的记录</p>
            </div>
        </section>

        <!-- PROCESSING SCREEN -->
        <section id="screen-processing" class="vs-proc vs-screen hidden">
            <div class="vs-procbar">
                <span class="vs-eyebrow" id="proc-status-title">解析中</span>
                <span class="vs-tag accent" id="proc-status-tag">RUNNING</span>
                <span class="vs-mono" style="margin-left: auto; font-size: 11px; color: var(--fg-subtle);">
                    <span id="proc-elapsed">0.0</span>s · <span id="proc-tokens">—</span>
                </span>
                <button class="vs-btn sm ghost" id="btn-proc-cancel" style="margin-left: 8px;">
                    <span class="material-symbols-outlined mi-sm">chevron_left</span>取消
                </button>
            </div>

            <div style="display: flex; gap: 14px; align-items: center; background: var(--ink-2); border: 1px solid var(--line); border-radius: 10px; padding: 14px;">
                <div id="proc-thumb" style="width: 112px; height: 63px; border-radius: 7px; flex-shrink: 0; background: #000; border: 1px solid var(--line); overflow: hidden; position: relative; display: flex; align-items: center; justify-content: center;">
                    <div class="vs-mark-triangle" style="border-left-width: 13px; border-top-width: 9px; border-bottom-width: 9px; margin-left: 3px;"></div>
                    <span id="proc-duration-label" style="position: absolute; bottom: 4px; right: 5px; font-family: var(--font-mono); font-size: 8.5px; color: #F4F1EA; background: rgba(0,0,0,0.6); padding: 0 4px; border-radius: 3px;">--:--</span>
                </div>
                <div style="flex: 1; min-width: 0;">
                    <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 5px;">
                        <span class="vs-tag sm" id="proc-platform-label">...</span>
                        <span id="proc-source-label" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle); letter-spacing: 0.04em;">...</span>
                    </div>
                    <div id="proc-title" style="font-size: 14.5px; font-weight: 600; color: var(--fg); line-height: 1.35; letter-spacing: -0.01em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">...</div>
                </div>
            </div>

            <div>
                <div class="vs-progress"><div id="proc-progress-bar" class="bar" style="width: 0%"></div></div>
                <div style="display: flex; justify-content: space-between; margin-top: 8px;">
                    <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">
                        <span id="proc-steps-done">0</span> / 5 步完成
                    </span>
                    <span id="proc-percent" class="vs-mono" style="font-size: 11px; color: var(--accent); font-weight: 600;">0%</span>
                </div>
            </div>

            <div style="flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 16px;">
                <div id="proc-stepper" style="background: var(--ink-2); border: 1px solid var(--line); border-radius: 12px; padding: 6px 16px; overflow-y: auto;"></div>
                <div class="vs-term">
                    <div class="bar">
                        <span class="dotr"><i style="background: #E0625C"></i><i style="background: #E0A340"></i><i style="background: #7FB89A"></i></span>
                        <span class="ttl">parse.log</span>
                    </div>
                    <div id="proc-log" class="out"></div>
                </div>
            </div>

            <div style="display: flex; align-items: center; gap: 12px;">
                <span id="proc-footer-msg" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle);">正在处理，请稍候…</span>
                <button id="proc-copy-log-btn" class="vs-btn sm hidden" type="button">
                    <span class="material-symbols-outlined mi-sm">content_copy</span>复制日志
                </button>
                <button id="proc-retry-btn" class="vs-btn sm hidden" type="button">
                    <span class="material-symbols-outlined mi-sm">refresh</span>重试
                </button>
                <button id="proc-done-btn" class="vs-btn lg" disabled style="margin-left: auto; opacity: 0.55;">
                    <span class="vs-spin" id="proc-btn-spinner" style="border-top-color: currentColor;"></span>
                    <span id="proc-btn-text">解析中…</span>
                </button>
            </div>
        </section>

        <!-- WORKBENCH SCREEN -->
        <section id="screen-workbench" class="vs-screen hidden" style="flex-direction: column;">
            <div class="vs-top">
                <div class="vs-tabs" id="workbench-tabs">
                    <button class="vs-tab active" data-tab="summary">全文总结</button>
                    <button class="vs-tab" data-tab="reading">原文细读</button>
                    <button class="vs-tab" data-tab="chapter">章节 <span class="count" id="wb-tab-chap-count">0</span></button>
                    <button class="vs-tab" data-tab="subs">字幕</button>
                    <button class="vs-tab" data-tab="thinking">思考</button>
                </div>
                <div style="margin-left: auto; display: flex; gap: 6px; align-items: center;">
                    <span id="wb-sync-status-badge" style="font-size: 11.5px; padding: 3px 8px; border-radius: 4px; display: none; align-items: center; gap: 4px;"></span>
                    <button class="vs-btn" id="btn-wb-sync"><span class="material-symbols-outlined mi-sm">sync</span>同步笔记</button>
                    <button class="vs-btn" id="btn-wb-copy"><span class="material-symbols-outlined mi-sm">content_copy</span>复制</button>
                    <button class="vs-btn primary" id="btn-wb-chat"><span class="material-symbols-outlined mi-sm">bolt</span>问答</button>
                    <div style="width: 1px; height: 20px; background: var(--line); margin: 0 4px;"></div>
                    <div class="vs-action-menu" id="wb-action-menu">
                        <button class="vs-btn ghost icon" id="btn-wb-more" type="button" aria-label="更多操作" aria-expanded="false"><span class="material-symbols-outlined">more_vert</span></button>
                        <div class="vs-menu-pop hidden" id="wb-more-menu">
                            <button type="button" id="btn-wb-export-md"><span class="material-symbols-outlined mi-sm">description</span>导出 Markdown</button>
                            <button type="button" id="btn-wb-export-srt"><span class="material-symbols-outlined mi-sm">subtitles</span>导出字幕 (SRT)</button>
                            <button type="button" id="btn-wb-export-vtt"><span class="material-symbols-outlined mi-sm">closed_caption</span>导出字幕 (VTT)</button>
                            <button type="button" id="btn-wb-export-txt"><span class="material-symbols-outlined mi-sm">article</span>导出文本</button>
                            <div style="height: 1px; background: var(--line); margin: 4px 0;"></div>
                            <button type="button" id="btn-wb-rewrite-menu"><span class="material-symbols-outlined mi-sm">edit_note</span>AI 总结改写</button>
                            <button type="button" id="btn-wb-proofread"><span class="material-symbols-outlined mi-sm">spellcheck</span>AI 字幕校对</button>
                        </div>
                    </div>
                </div>
            </div>

            <div class="workbench-grid">
                <div class="col-scroll">
                    <div class="vs-player" id="wb-player-wrap">
                        <iframe id="wb-player" style="position: absolute; inset: 0; width: 100%; height: 100%; border: 0;" src="about:blank" allowfullscreen></iframe>
                    </div>
                    <div class="vs-card" style="padding: 16px; display: flex; flex-direction: column; gap: 12px; margin-top: 14px;">
                        <div style="display: flex; align-items: center; gap: 10px;">
                            <div id="wb-author-avatar" style="width: 30px; height: 30px; border-radius: 50%; background: var(--ink-3); flex-shrink: 0;"></div>
                            <div style="flex: 1; min-width: 0;">
                                <div id="wb-author" style="font-size: 13px; font-weight: 600; color: var(--fg);">...</div>
                                <div id="wb-author-handle" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle);">...</div>
                            </div>
                            <button class="vs-btn sm">+ 订阅</button>
                        </div>
                        <h1 id="wb-title" style="font-size: 16px; font-weight: 600; letter-spacing: -0.01em; color: var(--fg); line-height: 1.35; margin: 0;">...</h1>
                        <div style="display: flex; gap: 14px; flex-wrap: wrap;">
                            <span class="vs-mono" id="wb-duration-wrap" style="font-size: 11px; color: var(--fg-muted);">
                                <span class="material-symbols-outlined mi-sm" style="vertical-align: -2px;">schedule</span>
                                <span id="wb-duration">--:--</span>
                            </span>
                            <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">
                                <span class="material-symbols-outlined mi-sm" style="vertical-align: -2px;">visibility</span>
                                <span id="wb-views">--</span>
                            </span>
                            <span style="margin-left: auto;" class="vs-tag dot ok">已总结</span>
                        </div>
                    </div>
                    <div class="vs-card" style="padding: 14px 14px 10px; margin-top: 14px;">
                        <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 10px;">
                            <span class="material-symbols-outlined mi-sm" style="color: var(--fg-muted);">list</span>
                            <span class="vs-eyebrow"><span id="wb-chap-label">章节</span> · <span id="wb-chap-count">0</span></span>
                        </div>
                        <div id="wb-chapters-list" style="display: flex; flex-direction: column; gap: 2px;"></div>
                    </div>
                </div>
                <div class="col-scroll col-right">
                    <!-- Summary Mode View -->
                    <div id="wb-summary-col" style="display: block;">
                        <div style="display: flex; flex-direction: column; gap: 26px; padding-bottom: 32px;">
                            <div class="vs-receipt">
                                <span class="vs-tag ok dot">总结完成</span>
                                <span class="seq">
                                    <b id="wb-parsed-at">...</b> · 用时 <span id="wb-proc-time">--</span>s · <span id="wb-tokens">...</span> tok
                                </span>
                            </div>
                            <div class="vs-statstrip" style="margin-top: 26px;">
                                <div class="vs-stat" id="wb-stat-duration-wrap"><span class="lbl"><span class="material-symbols-outlined mi-sm">schedule</span>时长</span><span class="val" id="wb-stat-duration">--:--</span></div>
                                <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">list</span>章节</span><span class="val" id="wb-stat-chap">0<span class="u">段</span></span></div>
                                <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">bolt</span>高亮</span><span class="val" id="wb-stat-hl">0<span class="u">条</span></span></div>
                                <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">language</span>语言</span><span class="val" id="wb-stat-lang" style="font-size: 15px;">ZH</span></div>
                            </div>
                            <section class="vs-block" style="margin-top: 26px;">
                                <header class="h"><span class="ix">01</span><h2>摘要</h2><span class="rule"></span></header>
                                <p id="wb-overview">...</p>
                            </section>
                            <section class="vs-block" style="margin-top: 26px;">
                                <header class="h"><span class="ix">02</span><h2>亮点</h2><span class="rule"></span><span class="meta"><span id="wb-hl-count">0</span> 条</span></header>
                                <div id="wb-highlights-list"></div>
                            </section>
                            <div id="wb-tags-list" class="vs-tags-inline" style="margin-top: 26px;"></div>
                            <section class="vs-block" style="margin-top: 26px;">
                                <header class="h"><span class="ix">03</span><h2>思考</h2><span class="rule"></span></header>
                                <div id="wb-thoughts-list" style="display: flex; flex-direction: column; gap: 10px;"></div>
                            </section>
                        </div>
                    </div>

                    <!-- Reading Mode View (Transcript) -->
                    <div id="wb-reading-col" class="vs-reading" style="display: none;">
                        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; padding: 0 4px;">
                            <span class="vs-eyebrow">全文字幕转写</span>
                            <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none;">
                                <input type="checkbox" id="chk-auto-scroll" checked style="accent-color: var(--accent);" />
                                <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">自动跟进播放进度</span>
                            </label>
                        </div>
                        <div style="margin-bottom: 12px; position: relative;">
                            <span class="material-symbols-outlined" style="position: absolute; left: 10px; top: 50%; transform: translateY(-50%); font-size: 16px; color: var(--fg-subtle);">search</span>
                            <input id="reading-search-input" type="text" class="vs-url" style="width: 100%; padding: 6px 10px 6px 32px; font-size: 12.5px;" placeholder="在字幕中搜索..." />
                        </div>
                        <div id="wb-reading-content"></div>
                    </div>
                </div>
            </div>
        </section>
    </div>

    <!-- Chat Drawer -->
    <aside id="chat-drawer" class="vs-chat" style="width: 356px; display: none;">
        <div class="hd">
            <span class="material-symbols-outlined mi-md" style="color: var(--accent);">bolt</span>
            <div style="flex: 1;">
                <div class="ti">智能问答</div>
                <div class="sub">AI CHAT ASSISTANT</div>
            </div>
            <button class="vs-btn ghost icon" id="btn-chat-close"><span class="material-symbols-outlined mi-sm">close</span></button>
        </div>
        <div class="body" id="chat-messages">
            <div class="msg"><div class="av"><span class="material-symbols-outlined" style="font-size: 14px;">bolt</span></div><div class="bubble"><div class="who">VIDSIGHT · 刚刚</div><div class="txt">嗨！关于这个视频，你想深入了解什么？</div></div></div>
        </div>
        <div class="compose"><div class="row"><textarea id="chat-input" placeholder="输入问题，按回车发送..."></textarea><div class="bar"><span class="toggle"><span class="material-symbols-outlined mi-sm">video_library</span> 关联视频</span><div class="right"><button class="vs-btn sm primary" id="btn-chat-send">发送</button></div></div></div></div>
    </aside>

    <!-- Settings Modal -->
    <div id="settings-modal" class="vs-screen hidden" style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 100; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
        <div class="vs-card" style="width: 100%; max-width: 480px; padding: 24px; display: flex; flex-direction: column; gap: 20px; box-shadow: var(--sh-4);">
            <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 8px;">
                <span class="material-symbols-outlined" style="color: var(--accent);">settings</span>
                <h2 style="font-size: 18px; font-weight: 600;">系统配置</h2>
                <button class="vs-btn ghost icon" style="margin-left: auto;" id="btn-settings-close"><span class="material-symbols-outlined mi-sm">close</span></button>
            </div>
            
            <div style="display: flex; flex-direction: column; gap: 14px; max-height: 50vh; overflow-y: auto; padding-right: 6px;">
                <div>
                    <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Base</label>
                    <input id="api_base" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="https://api.deepseek.com/v1" />
                </div>
                <div>
                    <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Key</label>
                    <input id="api_key" type="password" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="保存在浏览器本地" />
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                    <div>
                        <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">模型名称</label>
                        <input id="model" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="deepseek-chat" />
                    </div>
                    <div>
                        <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">温度 (Temp)</label>
                        <input id="temperature" type="number" step="0.1" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="0.2" />
                    </div>
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                    <div>
                        <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 模型 (Whisper)</label>
                        <select id="asr_model" class="vs-url" style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);">
                            <option value="tiny">tiny</option>
                            <option value="base" selected>base</option>
                            <option value="small">small</option>
                            <option value="medium">medium</option>
                        </select>
                    </div>
                    <div>
                        <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 语言</label>
                        <input id="asr_language" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="Chinese" />
                    </div>
                </div>

                <div>
                    <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">Zhihu Cookies (可选)</label>
                    <textarea id="zhihu_cookies" class="vs-url" rows="4" style="width: 100%; padding: 8px 12px; resize: vertical; font-family: monospace; font-size: 12px;" placeholder="粘贴浏览器导出的 Cookie：支持 Netscape 文件格式，或 name=value; name2=value2 字符串"></textarea>
                </div>

                <div style="display: flex; flex-direction: column; gap: 10px; margin-top: 4px;">
                    <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                        <input type="checkbox" id="use_llm" checked style="accent-color: var(--accent);" />
                        <span style="font-size: 13px; color: var(--fg);">启用 LLM 智能总结</span>
                    </label>
                    <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                        <input type="checkbox" id="allow_asr" checked style="accent-color: var(--accent);" />
                        <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
                    </label>
                    <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                        <input type="checkbox" id="allow_archive" style="accent-color: var(--accent);" />
                        <span style="font-size: 13px; color: var(--fg); font-weight: 600; color: var(--accent);">开启原始数据归档 (视频/图片/弹幕)</span>
                    </label>
                </div>

                <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
                    <h3 style="font-size: 13px; font-weight: 600; margin-bottom: 10px; color: var(--fg);">笔记自动同步</h3>
                    <div style="display: flex; flex-direction: column; gap: 10px;">
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion API Key</label>
                            <input id="notion_api_key" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="secret_..." />
                        </div>
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion Database/Page ID</label>
                            <input id="notion_parent_id" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="输入 32 位 Notion ID" />
                        </div>
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Obsidian Vault 路径</label>
                            <input id="obsidian_vault_path" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="例如: /Users/username/Obsidian/Vault" />
                        </div>
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App ID</label>
                            <input id="feishu_app_id" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="cli_..." />
                        </div>
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App Secret</label>
                            <input id="feishu_app_secret" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="App 密钥" />
                        </div>
                        <div>
                            <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 文件夹 Token (可选)</label>
                            <input id="feishu_folder_token" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="新建文档所在的文件夹 Token" />
                        </div>
                        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; margin-top: 4px;">
                            <input type="checkbox" id="sync_on_complete" style="accent-color: var(--accent);" />
                            <span style="font-size: 13px; color: var(--accent); font-weight: 600;">解析完成后自动同步笔记</span>
                        </label>
                    </div>
                </div>
            </div>

            <div style="border-top: 1px solid var(--line); padding-top: 14px; margin-top: 6px;">
                <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-settings-save">
                    保存配置
                </button>
            </div>
        </div>
    </div>

    <!-- AI Rewrite Modal -->
    <div id="rewrite-modal" class="vs-screen hidden" style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 101; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
        <div class="vs-card" style="width: 100%; max-width: 400px; padding: 20px; display: flex; flex-direction: column; gap: 16px; box-shadow: var(--sh-4);">
            <div style="display: flex; align-items: center; gap: 10px;">
                <span class="material-symbols-outlined" style="color: var(--accent);">edit_note</span>
                <h2 style="font-size: 16px; font-weight: 600;">AI 总结改写</h2>
                <button class="vs-btn ghost icon" style="margin-left: auto;" id="btn-rewrite-close"><span class="material-symbols-outlined mi-sm">close</span></button>
            </div>
            <div style="display: flex; flex-direction: column; gap: 12px;">
                <div>
                    <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">改写风格</label>
                    <select id="rewrite_style" class="vs-url" style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);">
                        <option value="concise">极简要点 (Concise)</option>
                        <option value="professional" selected>专业深入 (Professional)</option>
                        <option value="colloquial">通俗易懂 (Colloquial)</option>
                        <option value="detailed">详细全面 (Detailed)</option>
                    </select>
                </div>
                <div>
                    <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">自定义指令 (可选)</label>
                    <textarea id="rewrite_custom_prompt" class="vs-url" rows="3" style="width: 100%; padding: 8px 12px; resize: vertical; font-size: 12px;" placeholder="例如: 突出技术架构细节，使用 Markdown 表格..."></textarea>
                </div>
                <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
                    <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-rewrite-submit">
                        <span class="vs-spin hidden" id="rewrite-spinner" style="border-top-color: currentColor; margin-right: 6px;"></span>
                        开始改写
                    </button>
                </div>
            </div>
        </div>
    </div>

    <div id="toast-root" class="vs-toast-root" aria-live="polite" aria-atomic="true"></div>

    <div id="confirm-modal" class="vs-confirm hidden" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <div class="vs-confirm-card">
            <div class="vs-confirm-icon">
                <span class="material-symbols-outlined">warning</span>
            </div>
            <div class="vs-confirm-body">
                <h2 id="confirm-title">确认操作</h2>
                <p id="confirm-message">此操作不可撤销。</p>
                <div class="vs-confirm-actions">
                    <button class="vs-btn" id="confirm-cancel" type="button">取消</button>
                    <button class="vs-btn danger" id="confirm-ok" type="button">确认</button>
                </div>
            </div>
        </div>
    </div>
</div>
</template>
