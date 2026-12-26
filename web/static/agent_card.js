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
        if (mode === 'agent_card') return 'agent_card';
        if (mode === 'key_insights') return 'key_insights';
        return 'full';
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
        const hskRatio = p.hsk_to_total_ratio !== undefined && p.hsk_to_total_ratio !== null
            ? Math.max(0, safeNum(p.hsk_to_total_ratio, 0)) * 100
            : (npcKills > 0 ? (hsKills / npcKills) * 100 : 0);
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const bountiesPh = Math.max(0, safeNum(p.bounties_per_hour, 0));
        const totalH = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const lootRatio = npcKills > 0 ? (loot / npcKills) * 100 : 0;
        const lootPh = totalH > 0 ? (loot / totalH) : Math.max(0, safeNum(p.items_looted_per_hour, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));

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
                sub: en ? 'Active Dossier' : '現役檔案',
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
        const pveH = p.pve_playtime_hours !== undefined && p.pve_playtime_hours !== null
            ? Math.max(0, safeNum(p.pve_playtime_hours, 0))
            : Math.max(0, totalH - dzH);
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const kph = Math.max(0, safeNum(p.kills_per_hour, 0));
        const critRate = Math.max(0, safeNum(p.critical_hit_rate, 0));
        const realHs = Math.max(0, safeNum(p.real_hs_hit_rate, 0));
        const comm = Math.max(0, safeNum(p.commendation_score, 0));
        const exotics = Math.max(0, safeNum(p.crafted_exotics, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));

        let commSub;
        if (exotics > 0) {
            commSub = en ? `Exotics Crafted ${fmtInt(exotics)}` : `奇特製作 ${fmtInt(exotics)}`;
        } else {
            commSub = `Lv.${fmtInt(shdLevel)}`;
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
        const playtime = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const isActive = playtime > 0;

        // 非線性平滑（平方根曲線 + 活躍特工低分視覺底線 14；僅 0h 無資料時為 0）
        function smoothScore(ratio01) {
            if (!isActive) return 0;
            const r = Math.max(0, Math.min(1, Number.isFinite(ratio01) ? ratio01 : 0));
            return clamp0100(14 + 86 * Math.sqrt(r));
        }

        // 1. 暴擊輸出：真實暴擊率對照遊戲上限 60%
        const critRate = Math.max(0, safeNum(p.critical_hit_rate, 0));
        const critVal = smoothScore(critRate / 60);

        // 2. 爆頭精準：真實爆頭率（38% 滿分）與爆頭擊殺比（45% 滿分）綜合換算
        const realHs = Math.max(0, safeNum(p.real_hs_hit_rate, 0));
        const hsKills = Math.max(0, safeNum(p.headshot_kills, 0));
        const hskRatio = npcKills > 0 ? (hsKills / npcKills) * 100 : 0;
        const hsHitRatio = Math.min(1, realHs / 38);
        const hsKillRatio = Math.min(1, hskRatio / 45);
        const hsCombined = npcKills > 0 ? (hsHitRatio * 0.65 + hsKillRatio * 0.35) : hsHitRatio;
        const hsVal = smoothScore(hsCombined);

        // 3. 清圖效率：每小時 NPC 擊殺數（250/h 滿分）
        const kph = Math.max(0, safeNum(p.kills_per_hour, 0));
        const clearVal = smoothScore(kph / 250);

        // 4. 實戰資歷：全帳號總時數（2000h 滿分）與功勳分數（4500 滿分）綜合換算
        const comm = Math.max(0, safeNum(p.commendation_score, 0));
        const hoursRatio = Math.min(1, playtime / 2000);
        const commRatio = Math.min(1, comm / 4500);
        const expVal = smoothScore(hoursRatio * 0.60 + commRatio * 0.40);

        // 5. 戰場活躍：每小時開放世界 XP、懸賞與拾取活躍度綜合換算
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const rawXpPh = Math.max(0, safeNum(p.xp_per_hour, 0));
        const xpPh = rawXpPh > 0 ? rawXpPh : (playtime > 0 ? Math.max(0, safeNum(p.xp_ow, 0)) / playtime : 0);
        const rawBountiesPh = Math.max(0, safeNum(p.bounties_per_hour, 0));
        const bountiesPh = rawBountiesPh > 0 ? rawBountiesPh : (playtime > 0 ? bounties / playtime : 0);
        const rawLootPh = Math.max(0, safeNum(p.items_looted_per_hour, 0));
        const lootPh = rawLootPh > 0 ? rawLootPh : (playtime > 0 ? loot / playtime : 0);
        const xpRatio = Math.min(1, xpPh / 2500000);
        const bountyRatio = Math.min(1, bountiesPh / 2.0);
        const lootRatio = Math.min(1, lootPh / 80);
        const activityVal = smoothScore(xpRatio * 0.45 + bountyRatio * 0.25 + lootRatio * 0.30);

        // 6. 戰術專精：從技能/異常佔比、暗區/PvP 活躍度、四大派系最高擊殺數取最高分者
        const skillKills = Math.max(0, safeNum(p.skill_kills, 0));
        const statusKills = Math.max(0, safeNum(p.burn_kills, 0))
            + Math.max(0, safeNum(p.bleed_kills, 0))
            + Math.max(0, safeNum(p.shock_kills, 0))
            + Math.max(0, safeNum(p.ensnare_kills, 0));
        const techBranch = npcKills > 0 ? Math.min(1, ((skillKills + statusKills) / npcKills) / 0.45) : 0;

        const dzH = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const pvpKills = Math.max(0, safeNum(p.pvp_kills, 0));
        const rogueKills = Math.max(0, safeNum(p.rogue_kills, 0));
        const dzBranch = Math.min(1, (Math.min(1, dzH / 150) * 0.45) + (Math.min(1, pvpKills / 250) * 0.30) + (Math.min(1, rogueKills / 120) * 0.25));

        const topFactionKills = Math.max(
            Math.max(0, safeNum(p.black_tusk_kills, 0)),
            Math.max(0, safeNum(p.true_sons_kills, 0)),
            Math.max(0, safeNum(p.outcasts_kills, 0)),
            Math.max(0, safeNum(p.hyenas_kills, 0))
        );
        const factionBranch = Math.min(1, topFactionKills / 50000);
        const masteryVal = smoothScore(Math.max(techBranch, dzBranch, factionBranch));

        return {
            hasPrBaseline: false,
            isLowPlaytime: playtime < 30,
            notice: '',
            axes: [
                { key: 'crit', label: en ? 'CRIT OUTPUT' : '暴擊輸出', value: critVal },
                { key: 'headshot', label: en ? 'HS PRECISION' : '爆頭精準', value: hsVal },
                { key: 'clear', label: en ? 'CLEAR SPEED' : '清圖效率', value: clearVal },
                { key: 'experience', label: en ? 'COMBAT EXP' : '實戰資歷', value: expVal },
                { key: 'activity', label: en ? 'FIELD OPS' : '戰場活躍', value: activityVal },
                { key: 'mastery', label: en ? 'TAC MASTERY' : '戰術專精', value: masteryVal },
            ],
        };
    }

    function buildRadarSvg(axes, opts) {
        const list = Array.isArray(axes) && axes.length === 6 ? axes : [
            { label: 'CRIT', value: 0 },
            { label: 'HS', value: 0 },
            { label: 'SKILL', value: 0 },
            { label: 'CLEAR', value: 0 },
            { label: 'LOOT', value: 0 },
            { label: 'DZ', value: 0 },
        ];
        const o = opts || {};
        const W = safeNum(o.width, 500);
        const H = safeNum(o.height, 440);
        const cx = W / 2;
        const cy = H / 2;
        const maxR = safeNum(o.radius, 160);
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
            let lx;
            let ly;
            let anchor = 'middle';
            if (i === 0) {
                lx = cx;
                ly = cy - maxR - 34;
            } else if (i === 3) {
                lx = cx;
                ly = cy + maxR + 22;
            } else {
                const pt = pointAt(i, 1.0);
                const xPad = 8;
                lx = (i === 1 || i === 2) ? Number((pt.x + xPad).toFixed(2)) : Number((pt.x - xPad).toFixed(2));
                ly = Number((pt.y - 4).toFixed(2));
                anchor = (i === 1 || i === 2) ? 'start' : 'end';
            }
            const rawLbl = String(ax && ax.label ? ax.label : '');
            const safeLbl = rawLbl.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            return `<text x="${lx}" y="${ly}" text-anchor="${anchor}" fill="#E2E8F0" font-family="Noto Sans TC, Microsoft JhengHei, sans-serif" font-size="15" font-weight="700">${safeLbl}</text>`
                + `<text x="${lx}" y="${ly + 20}" text-anchor="${anchor}" fill="${accent}" font-family="JetBrains Mono, Consolas, monospace" font-size="18" font-weight="800">${v}</text>`;
        }).join('');

        return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;max-width:none;display:block;">`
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
