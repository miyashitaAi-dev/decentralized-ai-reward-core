# 実ネットワークで動かすための準備

**現在の対象はテストネット(Sepolia)だけ。メインネットには配備しない**(`scripts/deploy_round_testnet.js` は許可リスト外のチェーンを拒否する)。
理由: コントラクトは未監査で、罰則率・ロック期間などは仮の値。トークン報酬の法的確認も済んでいない。

## 用意するもの(人が行う)
- テストネット用のETH(ガス代。公開のfaucetで入手)。
- 役割ごとの**使い捨ての鍵**(デプロイ者・出題者・提出者・検証役 3〜5人)。実資金の入った鍵は使わない。
- RPCのURL(公開RPCや無料枠のもの)。
- 鍵・URL は**環境変数**で渡す(`DEPLOYER_KEY`、`SEPOLIA_RPC_URL`、検証役サーバーは `VALIDATOR_KEY`)。ファイルやログに書かない。

## 手順
1. **配備**: `SEPOLIA_RPC_URL=... DEPLOYER_KEY=... npx hardhat run scripts/deploy_round_testnet.js --network sepolia`
   → `deployments/sepolia.json` にアドレスが出る(鍵は含まれない)。`VALIDATOR_STAKE`(既定500)・`AUDIT_COUNT`(2)・`COMMITTEE_SIZE`(3)で調整。
2. **検証役の登録**(各検証役が自分の鍵で): `ACTION=mint` でテスト用トークンを得て → `ACTION=register`(`scripts/pool_cli.js`、`POOL=配備したアドレス`)。委員会の人数以上の登録が要る。
3. **出題・提出**: `createRound` / `submitBranch` は、既存の `lab/rounds.py` と `scripts/demo_round.js` の流れをもとに、各自の鍵で呼ぶ。
4. **締切後**: 誰かが `ACTION=draw`(乱数の種と委員会が決まる)。委員が動かなければ2日後に `ACTION=redraw`。
5. **確定**: 委員それぞれが `evaluation/validator_server.py` を自分の鍵で動かし、再計算して署名 → `finalize`。
6. **異議期間(3日)の後**に `claim`。

## 乱数について(強化済み)
`drawAudit` の種は、直前ブロックのハッシュ + `prevrandao`(PoSの乱数) + 全提出者の枝のコミットから作る。
呼ぶ側が選べない材料が混ざるが、ブロックの提案者がある程度の偏りを持たせる余地は残る。メインネット級の用途ではVRF(Chainlink等)か、コミット・リビール方式が要る。

## まだできていないこと(実運用の前に必要)
- **監査**: コントラクトの第三者監査。罰則率・ロック期間・預け金の額の見直し。
- **検証役サーバーの外部公開**: 現在は `127.0.0.1` のみ。別マシンで動かすには、認証・TLS・リクエストの検証が要る。
- **鍵管理**: 検証役の鍵の保管(HSM・ハードウェアウォレット等)。環境変数渡しは試験用。
- **トークン**: `TestToken` は誰でも発行できる。実トークンを使う場合は法的な確認(トークン報酬の扱い)が先。
- **データの置き場所**: 学習差分・学習データ・検査用データの保管と受け渡し(現在はローカルのファイル)。オンチェーンにあるのはハッシュだけ。
- **Sybil耐性**: 登録者を同一人物が占める問題は、預け金の額でしか抑えられない。
- **テストネットでの実走**: 未実施。ローカルのデモは完走済みだが、実チェーンの遅延・再編成・ガス代の影響は未確認。

## ガス代の目安(ローカルでの測定。`REPORT_GAS=true npx hardhat test`)
| 操作 | ガス(平均) |
|---|---|
| 配備(RoundPool) | 約439万(ブロック上限の約7%) |
| registerValidator | 約12.4万 |
| createRound | 約19万 |
| submitBranch | 約13.6万 |
| drawAudit | 約36万(提出者が多いと増える。最大100人で数十万ガス増) |
| redrawCommittee | 約32万 |
| finalize | 約26万(署名の人数分で増える) |
| slash / resolveChallenge | 約15万 / 約14万 |
| claim | 約7.8万 |

ガス代(円)は、そのときのガス価格とトークン価格で決まる。テストネットなら無料のETHで足りる。
実チェーンでの運用では、`submitBranch`(提出者ごと)と `finalize`(ラウンドごと)が主なコストになる。
