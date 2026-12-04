/* struct 图（theme/fig_struct.py 生成）的交互：
 *   - 请求体 / 响应体切换；
 *   - 鼠标移到字段上（触屏上点一下）显示说明：路径、类型、代码里怎么取、完整的值、作者的说明；
 *     相关字段（rel）和另一列的同名字段一起亮起来；
 *   - 图下的编号说明：悬停时高亮对应字段，点一下切到那一面并显示说明。
 * 不开 JS 时两面都显示，长说明直接列在图下。
 *
 * 说明不再浮在字段旁边（浮动框总会挡住别的字段，甚至挡住它正在讲的那段内容）：
 * 每张图底部（编号说明下面）有一块固定的说明区，悬停或点字段时把说明写进去。
 * 说明区原本的位置在屏幕下面时，把它往上挪到屏幕底部（只用 transform，不改排版；
 * mdBook 的 #mdbook-content 设了 overflow，CSS 的 sticky 在这里不起作用），但不挪到盖住正在看的字段。
 * 点一下字段才固定，固定后可以在说明区里滚动全文；点别处或按 Esc 收起。
 */
(function () {
    "use strict";

    var hideTimer = null;
    var showTimer = null;
    var active = null;   // {fig, el}
    var pinned = false;
    var GAP = 8;

    function dockOf(fig) {
        if (fig._stDock) return fig._stDock;
        var dock = document.createElement("div");
        dock.className = "st-tip st-dock";
        dock.setAttribute("role", "status");
        dock.setAttribute("aria-live", "polite");
        var cap = fig.querySelector("figcaption");
        if (cap) fig.insertBefore(dock, cap); else fig.appendChild(dock);
        fig._stDock = dock;
        return dock;
    }

    function text(tag, cls, value) {
        var el = document.createElement(tag);
        if (cls) el.className = cls;
        if (value != null) el.textContent = value;
        return el;
    }

    function fill(fig, item) {
        var t = dockOf(fig);
        t.innerHTML = "";
        if (item.note) {
            var head = text("div", "st-tip-head");
            head.appendChild(text("span", "st-badge st-badge-" + (item.tone || "hot"), String(item.num)));
            var note = text("span");
            note.innerHTML = item.note;           // 构建时已转义
            head.appendChild(note);
            t.appendChild(head);
        }
        var path = text("div", "st-tip-path");
        path.appendChild(text("span", null, (item.col ? item.col + " · " : "") +
                              (item.side === "request" ? "请求体" : "响应体")));
        path.appendChild(text("code", null, item.path));
        path.appendChild(text("span", null, item.type));
        t.appendChild(path);
        if (item.py) {
            var py = text("div", "st-tip-py", "代码里：");
            py.appendChild(text("code", null, item.py));
            t.appendChild(py);
        }
        var twin = item.twin && fig._stData[item.twin];
        if (twin) {
            var cmp = text("div", "st-tip-twin", "对比 " + twin.col + "：");
            cmp.appendChild(text("code", null, twin.short));
            if (item.short === twin.short) cmp.appendChild(text("span", "st-tip-same", "（相同）"));
            t.appendChild(cmp);
        }
        if (item.more) {
            var more = text("div", "st-tip-more");
            more.innerHTML = item.more;           // 构建时已转义
            t.appendChild(more);
        }
        if (item.value != null) {
            t.appendChild(text("div", "st-tip-value-label", "完整内容"));
            t.appendChild(text("div", "st-tip-value", item.value));
            if (!pinned && item.value.length > 160) {
                t.appendChild(text("div", "st-tip-foot", "点一下字段可以固定说明，在这里滚动看全文"));
            }
        }
    }

    function menuBottom() {
        var bar = document.getElementById("mdbook-menu-bar") || document.getElementById("menu-bar");
        var b = bar ? bar.getBoundingClientRect() : null;
        return b && b.bottom > 0 && b.bottom < 120 ? b.bottom : 0;
    }

    function stick(fig) {
        // 说明区在屏幕下面看不到时，往上挪到屏幕底部；不超过图的顶部，也不盖住正在看的字段
        var dock = fig._stDock;
        if (!dock) return;
        dock.style.transform = "";
        dock.classList.remove("st-dock-float");
        if (!dock.classList.contains("st-tip-on")) return;
        var d = dock.getBoundingClientRect();
        var need = d.bottom - (window.innerHeight - GAP);
        if (need <= 0) return;
        var root = fig.querySelector(".st-root") || fig;
        var limit = d.top - Math.max(root.getBoundingClientRect().top, menuBottom() + GAP);
        if (active && active.fig === fig) {
            limit = Math.min(limit, d.top - (active.el.getBoundingClientRect().bottom + GAP));
        }
        var up = Math.max(0, Math.min(need, limit));
        if (up > 0) {
            dock.style.transform = "translateY(" + (-Math.round(up)) + "px)";
            dock.classList.add("st-dock-float");
        }
    }

    function clearMarks() {
        var lit = document.querySelectorAll(".st-hover, .st-rel, .st-twin");
        for (var i = 0; i < lit.length; i++) lit[i].classList.remove("st-hover", "st-rel", "st-twin");
    }

    function show(fig, el, legendItem) {
        clearTimeout(hideTimer);
        clearTimeout(showTimer);
        var item = fig._stData[el.getAttribute("data-k")];
        if (!item) return;
        clearMarks();
        el.classList.add("st-hover");
        if (legendItem) legendItem.classList.add("st-hover");
        var related = [];
        (item.rel || []).forEach(function (k) {
            var other = fig.querySelector('.st-root [data-k="' + k + '"]');
            if (other) { other.classList.add("st-rel"); related.push(other); }
        });
        if (item.twin) {
            var twin = fig.querySelector('.st-root [data-k="' + item.twin + '"]');
            if (twin && twin.offsetParent !== null) { twin.classList.add("st-twin"); related.push(twin); }
        }
        if (active && active.fig !== fig && active.fig._stDock) {
            active.fig._stDock.classList.remove("st-tip-on", "st-tip-pinned");
        }
        fill(fig, item);
        var t = dockOf(fig);
        t.classList.toggle("st-tip-pinned", pinned);
        t.classList.add("st-tip-on");
        active = { fig: fig, el: el };
        stick(fig);
    }

    function showSoon(fig, el) {
        // 已经有说明框时立刻换内容；从空白处移进来时稍等一下，划过去不会闪
        clearTimeout(showTimer);
        clearTimeout(hideTimer);
        if (active) { show(fig, el); return; }
        showTimer = setTimeout(function () { show(fig, el); }, 90);
    }

    function hide() {
        clearTimeout(hideTimer);
        clearTimeout(showTimer);
        pinned = false;
        clearMarks();
        var was = active;
        active = null;
        if (was && was.fig._stDock) {
            was.fig._stDock.classList.remove("st-tip-on", "st-tip-pinned");
            stick(was.fig);
        }
    }

    function scheduleHide() {
        clearTimeout(showTimer);
        clearTimeout(hideTimer);
        hideTimer = setTimeout(hide, 140);
    }

    function pin(fig, el, legendItem) {
        pinned = true;
        show(fig, el, legendItem);
    }

    function setSide(fig, side) {
        var root = fig.querySelector(".st-root");
        if (!root || root.getAttribute("data-side") === side) return;
        hide();
        root.setAttribute("data-side", side);
        var tabs = fig.querySelectorAll(".st-tab");
        for (var i = 0; i < tabs.length; i++) {
            tabs[i].setAttribute("aria-pressed", tabs[i].getAttribute("data-side") === side ? "true" : "false");
        }
        markLegend(fig);
    }

    function markLegend(fig) {
        var root = fig.querySelector(".st-root");
        var toggle = root && root.classList.contains("st-toggle");
        var side = root ? root.getAttribute("data-side") : null;
        var items = fig.querySelectorAll(".st-legend li");
        for (var i = 0; i < items.length; i++) {
            items[i].classList.toggle("st-off", !!toggle && items[i].getAttribute("data-side") !== side);
        }
    }

    function fieldOf(fig, k) {
        return fig.querySelector('.st-root [data-k="' + k + '"]');
    }

    function visible(el) {
        return !!(el && el.offsetParent !== null);
    }

    function initFigure(fig) {
        var script = fig.querySelector(".st-data");
        if (!script) return;
        try {
            fig._stData = JSON.parse(script.textContent);
        } catch (err) {
            return;
        }
        var root = fig.querySelector(".st-root");

        var tabs = fig.querySelectorAll(".st-tab");
        for (var i = 0; i < tabs.length; i++) {
            tabs[i].addEventListener("click", function (e) {
                setSide(fig, e.currentTarget.getAttribute("data-side"));
            });
        }
        markLegend(fig);

        // 字段：鼠标悬停显示，移开稍等再收；点一下固定（触屏同样是点一下），再点别处收起
        root.addEventListener("pointerover", function (e) {
            if (e.pointerType !== "mouse" || pinned) return;
            var el = e.target.closest("[data-k]");
            if (el && root.contains(el)) showSoon(fig, el);
        });
        root.addEventListener("pointerout", function (e) {
            if (e.pointerType !== "mouse" || pinned) return;
            var el = e.target.closest("[data-k]");
            if (!el) return;
            var to = e.relatedTarget;
            if (to && el.contains(to)) return;
            if (to && to.closest && to.closest("[data-k]") && root.contains(to)) return;  // 交给 pointerover
            scheduleHide();
        });
        root.addEventListener("click", function (e) {
            var el = e.target.closest("[data-k]");
            if (!el || !root.contains(el) || e.target.closest(".st-tab")) return;
            e.stopPropagation();
            if (active && active.el === el && pinned) { hide(); return; }
            pin(fig, el);
        });

        // 键盘：带编号的色块可以用 Tab 走到，获得焦点时显示说明
        var marked = root.querySelectorAll(".st-mark[data-k], .st-mark > [data-k]");
        for (var m = 0; m < marked.length; m++) {
            (function (el) {
                el.tabIndex = 0;
                el.addEventListener("focus", function () { if (!pinned) show(fig, el); });
                el.addEventListener("blur", function () { if (!pinned) scheduleHide(); });
            })(marked[m]);
        }

        // 图下的编号说明
        var items = fig.querySelectorAll(".st-legend li");
        for (var j = 0; j < items.length; j++) {
            (function (li) {
                li.addEventListener("pointerenter", function (e) {
                    if (e.pointerType !== "mouse" || pinned) return;
                    var el = fieldOf(fig, li.getAttribute("data-k"));
                    if (visible(el)) show(fig, el, li);
                });
                li.addEventListener("pointerleave", function (e) {
                    if (e.pointerType === "mouse" && !pinned) scheduleHide();
                });
                li.addEventListener("click", function (e) {
                    e.stopPropagation();
                    setSide(fig, li.getAttribute("data-side"));
                    var el = fieldOf(fig, li.getAttribute("data-k"));
                    if (!el) return;
                    var r = el.getBoundingClientRect();
                    if (r.top < 60 || r.bottom > window.innerHeight - 40) {
                        el.scrollIntoView({ block: "center", behavior: "smooth" });
                        setTimeout(function () { pin(fig, el, li); }, 380);
                    } else {
                        pin(fig, el, li);
                    }
                });
            })(items[j]);
        }
    }

    function init() {
        var figs = document.querySelectorAll("figure.ccfig-struct");
        for (var i = 0; i < figs.length; i++) initFigure(figs[i]);
        document.addEventListener("click", function (e) {
            if (e.target.closest && e.target.closest(".st-dock")) return;
            if (active) hide();
        });
        document.addEventListener("keydown", function (e) {
            if (e.key === "Escape" && active) hide();
        });
        window.addEventListener("resize", function () { if (active && !pinned) hide(); });
        // 滚动时重新算说明区的位置（只有一张图的说明区开着）
        var ticking = false;
        window.addEventListener("scroll", function () {
            if (!active || ticking) return;
            ticking = true;
            requestAnimationFrame(function () { ticking = false; if (active) stick(active.fig); });
        }, { passive: true, capture: true });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
