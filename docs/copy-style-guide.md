# SuperDL copy style guide (voice & tone)

All user-visible copy (both consoles' locales JSON, the backend `core/messages.py`) follows this guide; banned words are enforced in CI by `scripts/check-copy-banned.sh`.
Tone: restrained, concrete, actionable; facts and consequences, not emotion or sales pitch.

## Sentence rules

1. **Title = noun phrase** ("Instances", "Billing"), no explanatory parentheses or subtitle; term definitions go in a tooltip (admin console) or a help article (user console).
2. **Button = verb + object**, ≤ 6 characters in zh-CN and about three words in en-US ("Create and start", "Generate enrollment command"); dangerous actions carry their object ("Release instance", not "Confirm").
3. **Empty state = one sentence + one action** ("No instances yet" + "Go to the market").
4. **A disabled tooltip states the precondition** ("Stop the instance before releasing it").
5. **Error = fact + next step** ("The data disk is mounted; release the instance first"); the backend message_key is the single source of constraint copy, the frontend does not rewrite it.
6. **Confirmation = consequence first** ("Force-stop this instance? The tail bill is settled immediately and the user is notified").
7. **Amounts / durations / dates go through the format functions**; copy never concatenates a bare currency symbol (use template keys such as `common.gbMonthPrice`).

## Prohibitions

- **Implementation details stay inside**: polling intervals, patrol periods, mechanism words such as outbox / poller / handler, repository paths, component versions.
  - **Exception: admin operations pages** (cluster, nodes, platform configuration) address operators, so K8s object names, namespaces, image and component versions, condition reasons and kubectl commands appear verbatim, without "translation". Still enforced: the banned-word list; patrol periods and polling intervals stay inside (they are implementation rhythm, not cluster facts); **the front of a diagnostic panel shows only checkable numbers and identifiers (x/y, versions, object names, addresses, durations), no adjectives**; business interpretation (stock, sellability) belongs to the capacity view, not the component view.
- **Internal jargon stays inside**: "post an adjustment", "port pool" and the like become actionable wording.
- **No empty promises**: unimplemented features are not written about; reserved features uniformly say "coming soon".
- **No slogan moulds**: the "A · B · C" triplet is limited to the hero, once.
- No exclamation marks, no emoji, no honorific 您 in zh-CN, no time promises ("up in one minute"). <!-- cjk-ok -->
- Banned words (CI-enforced, zh-CN): 智能、强大、轻松、一键、全方位、高效、极速、助力、赋能、颠覆、极致; 「一键加入」 and 「一键添加」 are allow-listed. <!-- cjk-ok -->

## User console: say what, link the why

The user console says what a thing is and what to do. Why it works that way, the rules and the edge cases are help-centre articles (`apps/web/src/locales/<lang>/help/*.md`), reached from the page through one `HelpLink`.

- **Each fact appears once.** A spec row does not repeat its model, VRAM or type in a second column or tag; an option chosen on one page is not asked again on the next.
- **Explanation budget.** No page subtitle; at most one line of secondary text per card, ≤ 20 Han characters in zh-CN; permanent banners only for arrears, expiry and failure. Field hints become a placeholder example or a help link.
- **Length gate.** A zh-CN value of the user console holds at most 40 Han characters (`apps/web/src/locales/locales.test.ts`); exceptions are listed key by key in `LONG_VALUE_ALLOW` (at most eight, each with its reason), and the test fails on an entry that no longer needs it.
- **Internal nouns stay inside** (CI-enforced by `scripts/check-copy-banned.sh` in both languages, whole word, any case): Ceph, cephx, HAMi, MIG, netgw0, LD_PRELOAD, K8s, Kubernetes, Pod, digest, node, scheduler, cluster, pool, ledger, and in zh-CN 节点、调度、集群、池、流水、您. <!-- cjk-ok -->
  - Scope: the user console catalogue (`web.json`), every help article, and the shared and error catalogues (`shared.json`, `errors.json`).
  - Skipped key prefixes: `org.storage.` and `orgs.mount` (the tenant enters their own storage cluster's credentials, so its terms are theirs), and the operator-only `status.node`, `nodes.`, `catalog.`, `metering.badNodeName`. A new operator-only error group is added to `ERRORS_ALLOW_PREFIXES` in the script.
- **Help articles follow the same voice**: second person, short sections, one `## Title {#id}` per section (the id is the deep-link anchor and is the same in both languages), numbers that are deployment policy written as `{{token}}` so they show the live value, links as `topic.md#id` (another article), `#id` (same article) or `{{console}}/path` (a console page). `apps/web/src/features/help/articles.test.ts` locks sections, tokens and links across both languages, and that every `HelpLink` in source points at an existing section.

## i18n companion rules

- New copy lands in zh-CN and en-US together; the English is rewritten with its own word order (plurals via `_one/_other`).
- Keys with a `count` parameter get plural variants on the en side; run `pnpm i18n:write` under `apps/web` / `apps/admin` before committing to fill them in.
- Platform-configuration field names / provider names / risk copy and policy parameter names also live in the locales (dynamically resolved keys must be listed in `preservePatterns` of `i18next.config.ts`); only regulatory registration names without an official English name (ICP filing, public security network filing) keep the Chinese term in en with an English explanation, allowed one by one through `allowCjkInEn` in `locales.test.ts`.

## Glossary

- **GPU type has two user-facing words**: 专用型 / Dedicated (a whole card) and 共享型 / Shared (a share of a card); CPU specs carry no type. Pool and isolation-mechanism names appear only in the admin console. <!-- cjk-ok -->
- **Fixed user-console nouns**: 实例 / instance, 实例盘 / instance disk, 数据盘 / data disk, 租户 / tenant, 租用 / rent, 收支明细 / transactions. <!-- cjk-ok -->
- Common technical abbreviations stay as-is in both languages: ID, IP, CUDA, Python, GPU, vCPU, SSH, API Key, JupyterLab, diff%.
- The brand wordmark (the `site_name` setting, default `SuperDL`) is not translated; the allow-listed zh-CN phrases for "join" / "add" are used verbatim.
