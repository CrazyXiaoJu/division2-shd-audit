(function (root, factory) {
    if (typeof module === 'object' && module.exports) {
        module.exports = factory();
    } else {
        root.SHD_AGENT_CARD = factory();
    }
}(typeof self !== 'undefined' ? self : this, function () {
    'use strict';

    function clamp0100(val) {
        if (val === null || val === undefined || val === '') return 0;
        const n = Number(val);
        if (!Number.isFinite(n)) return 0;
        return Math.max(0, Math.min(100, Math.round(n)));
    }

    function safeNum(val, fallback) {
        const n = Number(val);
        return Number.isFinite(n) ? n : (fallback || 0);
    }

    function fmtInt(val) {
        return Math.round(Math.max(0, safeNum(val, 0))).toLocaleString('en-US');
    }

    function normalizeReportMode(mode) {
        return mode === 'agent_card' ? 'agent_card' : 'full';
    }

    function sortTitlesCustomFirst(styleTags) {
        if (!Array.isArray(styleTags)) return [];
        const custom = [];
        const regular = [];
        for (let i = 0; i < styleTags.length; i++) {
            const t = styleTags[i];
            if (!t) continue;
            if (t.is_custom) custom.push(t);
            else regular.push(t);
        }
        return custom.concat(regular);
    }

    function selectCareerHighlights(player, isEn) {
        const p = player || {};
        const en = Boolean(isEn);

        // 1. 固定第一格：最常清剿派系
        const factions = [
            { key: 'black_tusk', kills: Math.max(0, safeNum(p.black_tusk_kills, 0)), zh: '黑色獠牙', en: 'Black Tusk' },
            { key: 'true_sons', kills: Math.max(0, safeNum(p.true_sons_kills, 0)), zh: '真實之子', en: 'True Sons' },
            { key: 'outcasts', kills: Math.max(0, safeNum(p.outcasts_kills, 0)), zh: '流亡者', en: 'Outcasts' },
            { key: 'hyenas', kills: Math.max(0, safeNum(p.hyenas_kills, 0)), zh: '鬣狗', en: 'Hyenas' },
        ];
        let topFaction = factions[0];
        for (let i = 1; i < factions.length; i++) {
            if (factions[i].kills > topFaction.kills) {
                topFaction = factions[i];
            }
        }
        const slot1 = topFaction.kills > 0
            ? {
                key: 'top_faction',
                label: en ? 'Top Faction Cleared' : '最常清剿派系',
                value: en ? topFaction.en : topFaction.zh,
                sub: en ? `${fmtInt(topFaction.kills)} Kills` : `${fmtInt(topFaction.kills)} 擊殺`,
                isFallback: false,
            }
            : {
                key: 'top_faction',
                label: en ? 'Top Faction Cleared' : '最常清剿派系',
                value: en ? 'No Records' : '尚無紀錄',
                sub: en ? '0 Kills' : '0 擊殺',
                isFallback: true,
            };

        // 2. 第 2、3 格：依玩家實際數據自動挑選最突出的 2 項非零亮點
        const rogueKills = Math.max(0, safeNum(p.rogue_kills, 0));
        const pvpKills = Math.max(0, safeNum(p.pvp_kills, 0));
        const dzHours = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const skillKills = Math.max(0, safeNum(p.skill_kills, 0));
        const statusKills = Math.max(0, safeNum(p.burn_kills, 0))
            + Math.max(0, safeNum(p.bleed_kills, 0))
            + Math.max(0, safeNum(p.shock_kills, 0))
            + Math.max(0, safeNum(p.ensnare_kills, 0));
        const techTotal = skillKills + statusKills;
        const hsKills = Math.max(0, safeNum(p.headshot_kills, 0));
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const hskRatio = npcKills > 0 ? (hsKills / npcKills) * 100 : 0;
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const bountiesPh = Math.max(0, safeNum(p.bounties_per_hour, 0));
        const totalH = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const lootRatio = npcKills > 0 ? (loot / npcKills) * 100 : 0;
        const lootPh = totalH > 0 ? (loot / totalH) : Math.max(0, safeNum(p.items_looted_per_hour, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));
        const gearScore = Math.max(0, safeNum(p.latest_gearscore, 0));

        const candidates = [];

        if (rogueKills > 0 || pvpKills > 0 || dzHours >= 1) {
            const dzScore = Math.min(100, (rogueKills / 150) * 45 + (pvpKills / 250) * 25 + (dzHours / 100) * 30);
            if (rogueKills > 0) {
                candidates.push({
                    key: 'dz_rogue',
                    score: dzScore,
                    label: en ? 'Rogue Agent Kills' : '叛變特工擊殺',
                    value: fmtInt(rogueKills),
                    sub: en ? `DZ ${dzHours.toFixed(1)}h · PvP ${fmtInt(pvpKills)}` : `暗區 ${dzHours.toFixed(1)}h · PvP ${fmtInt(pvpKills)}`,
                    isFallback: false,
                });
            } else {
                candidates.push({
                    key: 'dz_rogue',
                    score: dzScore,
                    label: en ? 'Dark Zone Ops' : '暗區實戰時數',
                    value: `${dzHours.toFixed(1)}h`,
                    sub: en ? `PvP ${fmtInt(pvpKills)} Kills` : `PvP ${fmtInt(pvpKills)} 擊殺`,
                    isFallback: false,
                });
            }
        }

        if (techTotal > 0) {
            const techScore = Math.min(100, (skillKills / 20000) * 60 + (statusKills / 8000) * 40);
            candidates.push({
                key: 'skill_status',
                score: techScore,
                label: skillKills >= statusKills
                    ? (en ? 'Skill & Status Kills' : '技能與異常擊殺')
                    : (en ? 'Status Effect Kills' : '異常狀態擊殺'),
                value: fmtInt(techTotal),
                sub: en
                    ? `Skill ${fmtInt(skillKills)} · Status ${fmtInt(statusKills)}`
                    : `技能 ${fmtInt(skillKills)} · 異常 ${fmtInt(statusKills)}`,
                isFallback: false,
            });
        }

        if (hsKills > 0) {
            const hsScore = Math.min(100, (hsKills / 25000) * 60 + (hskRatio / 45) * 40);
            candidates.push({
                key: 'headshot_kills',
                score: hsScore,
                label: en ? 'Headshot Kills' : '爆頭擊殺紀錄',
                value: fmtInt(hsKills),
                sub: en ? `HS Kill Share ${hskRatio.toFixed(1)}%` : `佔總擊殺 ${hskRatio.toFixed(1)}%`,
                isFallback: false,
            });
        }

        if (bounties > 0) {
            const bScore = Math.min(100, (bounties / 600) * 100);
            candidates.push({
                key: 'bounties',
                score: bScore,
                label: en ? 'Bounties' : '懸賞任務',
                value: en ? `${fmtInt(bounties)} Runs` : `${fmtInt(bounties)} 場`,
                sub: `${bountiesPh.toFixed(2)} /h`,
                isFallback: false,
            });
        }

        if (loot > 0) {
            const lScore = Math.min(100, (loot / 25000) * 100);
            const lootSub = npcKills > 0
                ? (en ? `Loot Ratio ${lootRatio.toFixed(1)}%` : `拾取比 ${lootRatio.toFixed(1)}%`)
                : (en ? `${lootPh.toFixed(1)} /h` : `${lootPh.toFixed(1)} 件/h`);
            candidates.push({
                key: 'loot',
                score: lScore,
                label: en ? 'Items Looted' : '拾取戰利品',
                value: fmtInt(loot),
                sub: lootSub,
                isFallback: false,
            });
        }

        candidates.sort((a, b) => b.score - a.score);
        const picked = candidates.slice(0, 2);

        if (picked.length < 2 && shdLevel > 0) {
            picked.push({
                key: 'agent_level',
                label: en ? 'Agent Level' : '特工等級',
                value: `Lv.${fmtInt(shdLevel)}`,
                sub: gearScore > 0 ? (en ? `Gear Score ${fmtInt(gearScore)}` : `裝備分數 ${fmtInt(gearScore)}`) : (en ? 'Active Dossier' : '現役檔案'),
                isFallback: false,
            });
        }

        while (picked.length < 2) {
            picked.push({
                key: 'no_record',
                label: en ? 'Career Highlight' : '生涯亮點',
                value: en ? 'No Records' : '尚無紀錄',
                sub: '—',
                isFallback: true,
            });
        }

        return [slot1, picked[0], picked[1]];
    }

    function buildAgentCardKpis(player, isEn) {
        const p = player || {};
        const en = Boolean(isEn);
        const totalH = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const dzH = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const pveH = Math.max(0, totalH - dzH);
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const kph = Math.max(0, safeNum(p.kills_per_hour, 0));
        const critRate = Math.max(0, safeNum(p.critical_hit_rate, 0));
        const realHs = Math.max(0, safeNum(p.real_hs_hit_rate, 0));
        const comm = Math.max(0, safeNum(p.commendation_score, 0));
        const exotics = Math.max(0, safeNum(p.crafted_exotics, 0));
        const gearScore = Math.max(0, safeNum(p.latest_gearscore, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));

        let commSub;
        if (exotics > 0) {
            commSub = en ? `Exotics Crafted ${fmtInt(exotics)}` : `奇特製作 ${fmtInt(exotics)}`;
        } else if (gearScore > 0) {
            commSub = en ? `Gear Score ${fmtInt(gearScore)}` : `裝備分數 ${fmtInt(gearScore)}`;
        } else {
            commSub = `SHD Lv.${fmtInt(shdLevel)}`;
        }

        return [
            {
                key: 'playtime',
                label: en ? 'Total Playtime' : '總遊玩時數',
                value: `${totalH.toFixed(1)}h`,
                sub: `PvE ${pveH.toFixed(1)}h · DZ ${dzH.toFixed(1)}h`,
            },
            {
                key: 'npc_kills',
                label: en ? 'Total NPC Kills' : 'NPC 總擊殺',
                value: fmtInt(npcKills),
                sub: en ? `${kph.toFixed(1)} /hr` : `${kph.toFixed(1)} 擊殺/h`,
            },
            {
                key: 'crit_rate',
                label: en ? 'Weapon Crit Rate' : '武器暴擊率',
                value: `${critRate.toFixed(1)}%`,
                sub: en ? `HS Rate ${realHs.toFixed(2)}%` : `爆頭率 ${realHs.toFixed(2)}%`,
            },
            {
                key: 'commendation',
                label: en ? 'Commendation' : '功勳分數',
                value: fmtInt(comm),
                sub: commSub,
            },
        ];
    }

    function computeRadarAxes(report, isEn) {
        const rep = report || {};
        const p = rep.player || {};
        const en = Boolean(isEn);
        const pop = rep.population_pr || null;
        const playtime = Math.max(0, safeNum(p.total_playtime_hours, 0));

        const prMap = {};
        if (pop && Array.isArray(pop.metrics)) {
            for (let i = 0; i < pop.metrics.length; i++) {
                const m = pop.metrics[i];
                if (m && m.key) {
                    prMap[m.key] = clamp0100(m.pr);
                }
            }
        }
        const hasPrBaseline = Boolean(
            pop && Number(pop.sample_size || 0) > 0 && Object.keys(prMap).length > 0 && playtime >= 30
        );
        const isLowPlaytime = playtime < 30;

        // 1. 暴擊輸出
        const critVal = clamp0100((Math.max(0, safeNum(p.critical_hit_rate, 0)) / 30) * 100);

        // 2. 爆頭準度 (優先 PR, 否則歸一化)
        const hsVal = (hasPrBaseline && prMap.real_hs_hit_rate !== undefined)
            ? prMap.real_hs_hit_rate
            : clamp0100((Math.max(0, safeNum(p.real_hs_hit_rate, 0)) / 45) * 100);

        // 3. 清圖效率 (優先 kills_per_hour / xp_per_hour PR, 否則歸一化)
        let clearVal;
        if (hasPrBaseline && prMap.kills_per_hour !== undefined) {
            clearVal = prMap.xp_per_hour !== undefined
                ? clamp0100((prMap.kills_per_hour * 0.65) + (prMap.xp_per_hour * 0.35))
                : prMap.kills_per_hour;
        } else {
            clearVal = clamp0100((Math.max(0, safeNum(p.kills_per_hour, 0)) / 220) * 100);
        }

        // 4. 資歷時數
        const hoursVal = playtime > 0
            ? clamp0100((Math.log10(1 + playtime) / Math.log10(1 + 2500)) * 100)
            : 0;

        // 5. 拾取懸賞
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const lootPart = loot > 0 ? (Math.log10(1 + loot) / Math.log10(1 + 40000)) * 60 : 0;
        const bountyPart = bounties > 0 ? (Math.log10(1 + bounties) / Math.log10(1 + 1000)) * 40 : 0;
        const lootBountyVal = clamp0100(lootPart + bountyPart);

        // 6. 暗區經歷
        const dzH = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const dzLv = Math.max(0, safeNum(p.dz_level, 0));
        const rogueKills = Math.max(0, safeNum(p.rogue_kills, 0));
        const dzPart = dzH > 0 ? (Math.log10(1 + dzH) / Math.log10(1 + 300)) * 65 : 0;
        const dzLvPart = dzLv > 0 ? (Math.min(50, dzLv) / 50) * 20 : 0;
        const roguePart = rogueKills > 0 ? (Math.log10(1 + rogueKills) / Math.log10(1 + 300)) * 15 : 0;
        const dzVal = clamp0100(dzPart + dzLvPart + roguePart);

        let notice;
        if (hasPrBaseline) {
            notice = en
                ? `PR Benchmark (N=${fmtInt(pop.sample_size)})`
                : `全服 PR 基準 (N=${fmtInt(pop.sample_size)})`;
        } else if (isLowPlaytime) {
            notice = en
                ? 'Playtime < 30h · Career Est.'
                : '時數 < 30h · 生涯估算基準';
        } else {
            notice = en
                ? 'No PR Sample · Career Est.'
                : '尚無 PR 樣本 · 生涯基準';
        }

        return {
            hasPrBaseline: hasPrBaseline,
            isLowPlaytime: isLowPlaytime,
            notice: notice,
            axes: [
                { key: 'crit', label: en ? 'CRIT OUTPUT' : '暴擊輸出', value: critVal },
                { key: 'headshot', label: en ? 'HS ACCURACY' : '爆頭準度', value: hsVal },
                { key: 'clear', label: en ? 'CLEAR SPEED' : '清圖效率', value: clearVal },
                { key: 'hours', label: en ? 'VETERAN HRS' : '資歷時數', value: hoursVal },
                { key: 'loot_bounty', label: en ? 'LOOT / BOUNTY' : '拾取懸賞', value: lootBountyVal },
                { key: 'dz', label: en ? 'DARK ZONE' : '暗區經歷', value: dzVal },
            ],
        };
    }

    function buildRadarSvg(axes, opts) {
        const list = Array.isArray(axes) && axes.length === 6 ? axes : [
            { label: 'CRIT', value: 0 },
            { label: 'HS', value: 0 },
            { label: 'CLEAR', value: 0 },
            { label: 'HOURS', value: 0 },
            { label: 'LOOT', value: 0 },
            { label: 'DZ', value: 0 },
        ];
        const o = opts || {};
        const W = safeNum(o.width, 480);
        const H = safeNum(o.height, 420);
        const cx = W / 2;
        const cy = H / 2;
        const maxR = safeNum(o.radius, 142);
        const accent = o.accent || '#FF6B00';
        const fillRgba = o.fillRgba || 'rgba(255, 107, 0, 0.24)';

        const pointAt = function (idx, ratio) {
            const angle = (-Math.PI / 2) + (idx * (Math.PI * 2) / 6);
            const r = maxR * ratio;
            return {
                x: Number((cx + Math.cos(angle) * r).toFixed(2)),
                y: Number((cy + Math.sin(angle) * r).toFixed(2)),
            };
        };

        const rings = [0.25, 0.5, 0.75, 1.0].map(function (ratio) {
            const pts = [];
            for (let i = 0; i < 6; i++) {
                const pt = pointAt(i, ratio);
                pts.push(`${pt.x},${pt.y}`);
            }
            const stroke = ratio === 1.0 ? 'rgba(255,255,255,0.22)' : 'rgba(255,255,255,0.09)';
            return `<polygon points="${pts.join(' ')}" fill="none" stroke="${stroke}" stroke-width="${ratio === 1.0 ? '1.3' : '1'}" />`;
        }).join('');

        const spokes = list.map(function (_, i) {
            const outer = pointAt(i, 1.0);
            return `<line x1="${cx}" y1="${cy}" x2="${outer.x}" y2="${outer.y}" stroke="rgba(255,255,255,0.10)" stroke-width="1" />`;
        }).join('');

        const dataPts = list.map(function (ax, i) {
            const v = clamp0100(ax ? ax.value : 0);
            const ratio = Math.max(0.04, v / 100);
            return pointAt(i, ratio);
        });
        const polyPoints = dataPts.map(function (pt) { return `${pt.x},${pt.y}`; }).join(' ');
        const dots = dataPts.map(function (pt) {
            return `<circle cx="${pt.x}" cy="${pt.y}" r="4.6" fill="${accent}" stroke="#090C10" stroke-width="1.8" />`;
        }).join('');

        const labels = list.map(function (ax, i) {
            const v = clamp0100(ax ? ax.value : 0);
            const labelDist = (i === 0 || i === 3) ? 1.14 : 1.08;
            const labelPt = pointAt(i, labelDist);
            let anchor = 'middle';
            if (i === 1 || i === 2) anchor = 'start';
            else if (i === 4 || i === 5) anchor = 'end';
            const dyTitle = i === 0 ? -16 : (i === 3 ? 8 : -2);
            const rawLbl = String(ax && ax.label ? ax.label : '');
            const safeLbl = rawLbl.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            return `<text x="${labelPt.x}" y="${labelPt.y + dyTitle}" text-anchor="${anchor}" fill="#E2E8F0" font-family="Noto Sans TC, Microsoft JhengHei, sans-serif" font-size="15.5" font-weight="700">${safeLbl}</text>`
                + `<text x="${labelPt.x}" y="${labelPt.y + dyTitle + 20}" text-anchor="${anchor}" fill="${accent}" font-family="JetBrains Mono, Consolas, monospace" font-size="17.5" font-weight="800">${v}</text>`;
        }).join('');

        return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">`
            + rings
            + spokes
            + `<polygon points="${polyPoints}" fill="${fillRgba}" stroke="${accent}" stroke-width="2.6" stroke-linejoin="round" />`
            + dots
            + labels
            + `</svg>`;
    }

    return {
        clamp0100: clamp0100,
        normalizeReportMode: normalizeReportMode,
        sortTitlesCustomFirst: sortTitlesCustomFirst,
        selectCareerHighlights: selectCareerHighlights,
        buildAgentCardKpis: buildAgentCardKpis,
        computeRadarAxes: computeRadarAxes,
        buildRadarSvg: buildRadarSvg,
    };
}));
