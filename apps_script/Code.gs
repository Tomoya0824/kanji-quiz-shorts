/**
 * クイズショート自動投稿（Google Apps Script）
 *
 * 1時間ごとに実行され、次のことを行う：
 *  1. GitHub の queue.json に載っている未投稿の動画を、古い順に1本だけ YouTube へ公開投稿する
 *  2. 投稿結果と全動画の再生数を GitHub の status.json に書き込む（Claude はこれを読む）
 *  3. 答えのコメントには定型文で返信し、感想・質問などのコメントは status.json の comments_pending に出す。
 *     Claude が考えた返信を reply_queue.json に積むと、次の実行でそのまま返信する（2026-12-29 オーナー了承）
 *
 * 必要な設定：
 *  - サービス「YouTube Data API v3」（識別子 YouTube）… appsscript.json で追加済み
 *  - サービス「YouTube Analytics API」（識別子 YouTubeAnalytics）… 視聴維持率の取得用（任意。未追加でも投稿は動く）
 *  - スクリプト プロパティ GITHUB_TOKEN … このリポジトリだけに Contents の読み書き権限を持つトークン
 */

const OWNER = 'Tomoya0824';
const REPO = 'kanji-quiz-shorts';
const REPO_RAW = 'https://raw.githubusercontent.com/' + OWNER + '/' + REPO + '/main/';
const MAX_UPLOADS_PER_DAY = 4;          // 安全のための上限（日本時間で1日あたり。ショート3本＋日曜のまとめ動画1本）
const STATS_INTERVAL_HOURS = 3;         // 再生数を書き込む間隔
const SCRIPT_VERSION = '2026-12-29a';   // Claude が「貼り替え済みか」を status.json で確かめるための目印
const THUMBS_PER_RUN = 2;
const REPLY_MAX_PER_DAY = 20;           // コメントへの自動返信の1日の上限（API の1日の上限に収めるため）
const REPLY_DAYS = 7;                   // 公開から何日以内の動画のコメントに返信するか
const REPLY_CORRECT = '正解です！🎉 よく知っていましたね。また明日も挑戦してね！';
const REPLY_WRONG = 'おしい！🙌 正解は動画の最後でチェックしてね。また明日も挑戦してね！';               // 1回の実行で表紙を設定する本数（API の1日の上限に収めるため）

/** 時間主導トリガー（1時間ごと）で実行する本体。 */
function uploadNext() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;      // 前回の実行がまだ動いていたら何もしない
  const props = PropertiesService.getScriptProperties();
  let changed = false;
  try {
    const uploaded = JSON.parse(props.getProperty('uploaded') || '{}');
    const today = Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
    const todayCount = Object.values(uploaded).filter(u => u.date === today && u.at).length;

    if (todayCount < MAX_UPLOADS_PER_DAY) {
      const queue = fetchJson_(REPO_RAW + 'queue.json');
      const next = (queue.items || [])
        .filter(it => !uploaded[it.nnn])
        .sort((a, b) => a.nnn.localeCompare(b.nnn))[0];
      if (next) {
        const blob = UrlFetchApp.fetch(REPO_RAW + next.video_path + '?t=' + Date.now())
          .getBlob().setName(next.nnn + '.mp4').setContentType('video/mp4');
        const resource = {
          snippet: {
            title: next.title,
            description: next.description,
            tags: next.tags || [],
            categoryId: '27',
            defaultLanguage: 'ja',
            defaultAudioLanguage: 'ja',
          },
          status: {
            privacyStatus: next.privacy || 'public',
            selfDeclaredMadeForKids: false,
            embeddable: true,
            publicStatsViewable: true,
          },
        };
        const res = YouTube.Videos.insert(resource, 'snippet,status', blob, { notifySubscribers: true });
        uploaded[next.nnn] = { id: res.id, date: today, at: new Date().toISOString() };
        props.setProperty('uploaded', JSON.stringify(uploaded));
        props.deleteProperty('last_error');
        changed = true;
      }
    }
  } catch (e) {
    props.setProperty('last_error', new Date().toISOString() + ' ' + String(e));
    changed = true;
  }
  try {
    if (setThumbnails_()) changed = true;   // 投稿済みショートに、答えの出ていない表紙を設定する
  } catch (e) {
    props.setProperty('thumbs_error', new Date().toISOString() + ' ' + String(e).slice(0, 300));
    changed = true;
  }
  try {
    if (replyComments_()) changed = true;   // 答えのコメントに「正解です！」などと返信する
  } catch (e) {
    props.setProperty('reply_error', new Date().toISOString() + ' ' + String(e).slice(0, 300));
    changed = true;
  } finally {
    lock.releaseLock();
  }

  const last = Number(props.getProperty('last_status_push') || 0);
  if (changed || Date.now() - last > STATS_INTERVAL_HOURS * 3600 * 1000) {
    pushStatus();
  }
}

/** 投稿結果と再生数を GitHub の status.json に書き込む。手動実行で動作確認にも使う。 */
function pushStatus() {
  const props = PropertiesService.getScriptProperties();
  const uploaded = JSON.parse(props.getProperty('uploaded') || '{}');

  // Apps Script 以外（Zapier）で投稿した動画も含めて、queue.json の already_uploaded からIDを集める
  let extra = [];
  try {
    const queue = fetchJson_(REPO_RAW + 'queue.json');
    extra = (queue.already_uploaded || []).map(u => u.id);
  } catch (e) { /* queue が読めなくても続行 */ }

  const ids = Array.from(new Set(Object.values(uploaded).map(u => u.id).concat(extra)));
  const stats = {};
  for (let i = 0; i < ids.length; i += 50) {
    const r = YouTube.Videos.list('statistics', { id: ids.slice(i, i + 50).join(',') });
    (r.items || []).forEach(v => {
      stats[v.id] = {
        views: Number(v.statistics.viewCount || 0),
        likes: Number(v.statistics.likeCount || 0),
        comments: Number(v.statistics.commentCount || 0),
      };
    });
  }
  const status = {
    updated: new Date().toISOString(),
    last_error: props.getProperty('last_error') || null,
    uploaded: uploaded,
    stats: stats,
    analytics: fetchAnalytics_(ids),
    thumbs: JSON.parse(props.getProperty('thumbs') || '{}'),
    thumbs_error: props.getProperty('thumbs_error') || null,
    channel: fetchChannel_(),
    replies: JSON.parse(props.getProperty('replies_log') || '[]').slice(-30),
    reply_error: props.getProperty('reply_error') || null,
    comments_pending: Object.values(JSON.parse(props.getProperty('comments_pending') || '{}')),
    script_version: SCRIPT_VERSION,
  };
  githubPut_('status.json', JSON.stringify(status, null, 2), 'Apps Script: 投稿結果と再生数を更新');
  props.setProperty('last_status_push', String(Date.now()));
}

/** チャンネル全体の登録者数・総再生数・動画数（1ユニット）。失敗しても投稿は止めない。 */
function fetchChannel_() {
  try {
    const s = YouTube.Channels.list('statistics', { mine: true }).items[0].statistics;
    return { subscribers: Number(s.subscriberCount || 0), views: Number(s.viewCount || 0), videos: Number(s.videoCount || 0) };
  } catch (e) {
    return { error: String(e).slice(0, 200) };
  }
}

/** 最初に1回だけ手動で実行：1時間ごとのトリガーを作る（作り直しても安全）。 */
function setup() {
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'uploadNext')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('uploadNext').timeBased().everyHours(1).create();
  YouTube.Channels.list('snippet', { mine: true });
  UrlFetchApp.fetch(REPO_RAW + 'README.md');
}

/** すでに Zapier で投稿した動画を記録に登録しておく（二重投稿防止）。 */
function registerExisting() {
  const props = PropertiesService.getScriptProperties();
  const uploaded = JSON.parse(props.getProperty('uploaded') || '{}');
  const queue = fetchJson_(REPO_RAW + 'queue.json');
  (queue.already_uploaded || []).forEach(u => {
    if (!uploaded[u.nnn]) uploaded[u.nnn] = { id: u.id, date: u.date, at: null };
  });
  props.setProperty('uploaded', JSON.stringify(uploaded));
}

/** 動作確認用：ブラウザで開くと status と同じ内容を表示する。 */
function doGet() {
  const props = PropertiesService.getScriptProperties();
  return ContentService.createTextOutput(JSON.stringify({
    last_error: props.getProperty('last_error') || null,
    uploaded: JSON.parse(props.getProperty('uploaded') || '{}'),
  })).setMimeType(ContentService.MimeType.JSON);
}

/**
 * 動画ごとの視聴維持（平均視聴率％・平均視聴秒数など）を YouTube Analytics API から取る。
 * Analytics は2〜3日遅れで集計されるため、投稿直後の動画は出ないことがある。
 * サービス未追加・権限なしの場合は {error: …} を返し、投稿や再生数の更新は止めない。
 */
function fetchAnalytics_(ids) {
  try {
    if (typeof YouTubeAnalytics === 'undefined') return { error: 'YouTubeAnalytics サービス未追加' };
    const end = Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
    const out = {};
    for (let i = 0; i < ids.length; i += 50) {
      const r = YouTubeAnalytics.Reports.query({
        ids: 'channel==MINE',
        startDate: '2026-11-01',
        endDate: end,
        metrics: 'views,averageViewDuration,averageViewPercentage,likes,shares,subscribersGained',
        dimensions: 'video',
        filters: 'video==' + ids.slice(i, i + 50).join(','),
        maxResults: 50,
      });
      const cols = (r.columnHeaders || []).map(h => h.name);
      (r.rows || []).forEach(row => {
        const o = {};
        cols.forEach((c, j) => { if (c !== 'video') o[c] = row[j]; });
        out[row[cols.indexOf('video')]] = o;
      });
    }
    return { as_of: end, videos: out };
  } catch (e) {
    return { error: String(e).slice(0, 200) };
  }
}

/**
 * チャンネルの一覧に答えが見えないよう、videos/NNN_cover.jpg を各ショートの表紙（サムネイル）に設定する。
 * 投稿直後は YouTube の処理が終わるまで待つ（処理中に設定すると反映されないため）。
 * 権限エラー（チャンネル未確認など）が出たら24時間は試さない。結果は status.json の thumbs に出る。
 */
function setThumbnails_() {
  const props = PropertiesService.getScriptProperties();
  const blockedUntil = Number(props.getProperty('thumbs_blocked_until') || 0);
  if (Date.now() < blockedUntil) return false;
  const uploaded = JSON.parse(props.getProperty('uploaded') || '{}');
  const thumbs = JSON.parse(props.getProperty('thumbs') || '{}');
  const todo = Object.keys(uploaded)
    .filter(n => !thumbs[n])   // ショートもまとめ動画（LNNN）も
    .sort((a, b) => b.localeCompare(a))   // 新しい動画から
    .slice(0, THUMBS_PER_RUN);
  let changed = false;
  for (const n of todo) {
    const id = uploaded[n].id;
    const v = YouTube.Videos.list('status,processingDetails', { id: id }).items || [];
    if (!v.length) { thumbs[n] = { error: 'video not found' }; changed = true; continue; }
    const st = v[0].processingDetails ? v[0].processingDetails.processingStatus : '';
    if (v[0].status.uploadStatus !== 'processed' && st !== 'succeeded') continue;  // まだ処理中：次回
    const res = UrlFetchApp.fetch(REPO_RAW + 'videos/' + n + '_cover.jpg?t=' + Date.now(), { muteHttpExceptions: true });
    if (res.getResponseCode() !== 200) { thumbs[n] = { error: 'no cover ' + res.getResponseCode() }; changed = true; continue; }
    try {
      YouTube.Thumbnails.set(id, res.getBlob().setContentType('image/jpeg'));
      thumbs[n] = { at: new Date().toISOString() };
      props.deleteProperty('thumbs_error');
    } catch (e) {
      const msg = String(e);
      props.setProperty('thumbs_error', new Date().toISOString() + ' ' + n + ' ' + msg.slice(0, 300));
      if (/forbidden|permission|403|verif/i.test(msg)) {
        props.setProperty('thumbs_blocked_until', String(Date.now() + 24 * 3600 * 1000));
        props.setProperty('thumbs', JSON.stringify(thumbs));
        return true;
      }
      thumbs[n] = { error: msg.slice(0, 120) };
    }
    changed = true;
  }
  props.setProperty('thumbs', JSON.stringify(thumbs));
  return changed;
}

/** 動作確認用：手動で実行すると表紙の設定を1回だけ試す（結果は実行ログと status.json に出る）。 */
function testThumbnails() {
  PropertiesService.getScriptProperties().deleteProperty('thumbs_blocked_until');
  Logger.log(setThumbnails_());
  Logger.log(PropertiesService.getScriptProperties().getProperty('thumbs'));
  Logger.log(PropertiesService.getScriptProperties().getProperty('thumbs_error'));
  pushStatus();
}

/**
 * 公開から REPLY_DAYS 日以内のショートに付いた新しいコメントを読み、答えが書かれていれば返信する。
 * 正解だけを含む → REPLY_CORRECT、ほかの選択肢だけを含む → REPLY_WRONG（答えは書かない）、
 * どちらとも言えない・長い感想など → 返信しない。1コメントに1回だけ。結果は status.json の replies に出る。
 */
function replyComments_() {
  const props = PropertiesService.getScriptProperties();
  const blockedUntil = Number(props.getProperty('reply_blocked_until') || 0);
  if (Date.now() < blockedUntil) return false;
  const today = Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
  const day = JSON.parse(props.getProperty('reply_day') || '{}');
  let count = day.date === today ? day.count : 0;
  if (count >= REPLY_MAX_PER_DAY) return false;

  let myId = props.getProperty('my_channel_id');
  if (!myId) { myId = YouTube.Channels.list('id', { mine: true }).items[0].id; props.setProperty('my_channel_id', myId); }
  const seen = JSON.parse(props.getProperty('reply_seen') || '{}');   // コメントID → 処理した時刻
  const log = JSON.parse(props.getProperty('replies_log') || '[]');
  const uploaded = JSON.parse(props.getProperty('uploaded') || '{}');
  const since = Date.now() - REPLY_DAYS * 24 * 3600 * 1000;
  const pending = JSON.parse(props.getProperty('comments_pending') || '{}');   // スレッドID → コメント
  let changed = false;

  // Claude が reply_queue.json に積んだ返信を送る
  let rq = { items: [] };
  try { rq = fetchJson_(REPO_RAW + 'reply_queue.json'); } catch (e) { /* 無ければ何もしない */ }
  for (const it of (rq.items || [])) {
    if (count >= REPLY_MAX_PER_DAY) break;
    if (!it.thread_id || !it.reply || !pending[it.thread_id]) continue;   // 返信済み・対象外
    try {
      YouTube.Comments.insert({ snippet: { parentId: it.thread_id, textOriginal: String(it.reply).slice(0, 500) } }, 'snippet');
      count++;
      log.push({ nnn: pending[it.thread_id].nnn, at: new Date().toISOString(), comment: String(pending[it.thread_id].comment).slice(0, 40), verdict: 'custom', reply: String(it.reply).slice(0, 80) });
      delete pending[it.thread_id];
      changed = true;
      props.deleteProperty('reply_error');
    } catch (e) {
      props.setProperty('reply_error', new Date().toISOString() + ' custom ' + String(e).slice(0, 300));
      if (/forbidden|permission|insufficient|scope|403/i.test(String(e))) break;
      if (/notFound|404/i.test(String(e))) { delete pending[it.thread_id]; changed = true; }   // コメントが消された
    }
  }

  const targets = Object.keys(uploaded).filter(n => !n.startsWith('L') && uploaded[n].at && Date.parse(uploaded[n].at) > since);
  for (const n of targets) {
    if (count >= REPLY_MAX_PER_DAY) break;
    let threads;
    try {
      threads = YouTube.CommentThreads.list('snippet', { videoId: uploaded[n].id, maxResults: 50, order: 'time', textFormat: 'plainText' }).items || [];
    } catch (e) { continue; }   // コメントが無効な動画など
    // 返信の無い感想・質問などを comments_pending に集める（Claude が返信を考える）
    const backfill = !props.getProperty('pending_backfilled');   // 新しい版の初回だけ、処理済みのコメントも見直す
    let quiz = null;
    for (const th of threads) {
      const top = th.snippet.topLevelComment.snippet;
      const mine = top.authorChannelId && top.authorChannelId.value === myId;
      if (th.snippet.totalReplyCount > 0 || mine) {
        if (pending[th.id]) { delete pending[th.id]; changed = true; }
      } else if (backfill && seen[th.id] && !pending[th.id]) {
        if (!quiz) { try { quiz = fetchJson_(REPO_RAW + 'quizzes/' + n + '.json'); } catch (e) { break; } }
        if (!judgeAnswer_(top.textDisplay || top.textOriginal || '', quiz)) {
          pending[th.id] = { thread_id: th.id, nnn: n, comment: String(top.textDisplay || top.textOriginal || '').slice(0, 200), author: String(top.authorDisplayName || '').slice(0, 40), at: top.publishedAt };
          changed = true;
        }
      }
    }
    const fresh = threads.filter(th => !seen[th.id]);
    if (!fresh.length) continue;
    if (!quiz) { try { quiz = fetchJson_(REPO_RAW + 'quizzes/' + n + '.json'); } catch (e) { continue; } }
    for (const th of fresh) {
      seen[th.id] = Date.now(); changed = true;
      const top = th.snippet.topLevelComment.snippet;
      if (top.authorChannelId && top.authorChannelId.value === myId) continue;   // 自分のコメント
      if (th.snippet.totalReplyCount > 0) continue;                               // すでに返信がある
      const verdict = judgeAnswer_(top.textDisplay || top.textOriginal || '', quiz);
      if (!verdict) {
        pending[th.id] = { thread_id: th.id, nnn: n, comment: String(top.textDisplay || top.textOriginal || '').slice(0, 200), author: String(top.authorDisplayName || '').slice(0, 40), at: top.publishedAt };
        continue;
      }
      if (count >= REPLY_MAX_PER_DAY) break;
      try {
        YouTube.Comments.insert({ snippet: { parentId: th.id, textOriginal: verdict === 'correct' ? REPLY_CORRECT : REPLY_WRONG } }, 'snippet');
        count++;
        log.push({ nnn: n, at: new Date().toISOString(), comment: String(top.textDisplay || '').slice(0, 40), verdict: verdict });
        props.deleteProperty('reply_error');
      } catch (e) {
        const msg = String(e);
        props.setProperty('reply_error', new Date().toISOString() + ' ' + n + ' ' + msg.slice(0, 300));
        if (/forbidden|permission|insufficient|scope|403/i.test(msg)) {
          props.setProperty('reply_blocked_until', String(Date.now() + 24 * 3600 * 1000));
          delete seen[th.id];   // 権限を直したら返信できるように、未処理に戻す
          break;
        }
      }
    }
  }
  // 古い記録を捨てる（14日）
  const cut = Date.now() - 14 * 24 * 3600 * 1000;
  Object.keys(seen).forEach(k => { if (seen[k] < cut) delete seen[k]; });
  props.setProperty('reply_seen', JSON.stringify(seen));
  Object.keys(pending).forEach(k => { if (Date.parse(pending[k].at || 0) < cut) delete pending[k]; });
  props.setProperty('comments_pending', JSON.stringify(pending));
  props.setProperty('pending_backfilled', '1');
  props.setProperty('replies_log', JSON.stringify(log.slice(-100)));
  props.setProperty('reply_day', JSON.stringify({ date: today, count: count }));
  return changed;
}

/** コメントが正解か。'correct' / 'wrong' / null（判定しない）を返す。 */
function judgeAnswer_(text, quiz) {
  const norm = s => String(s).normalize('NFKC').toUpperCase()
    .replace(/[\u30A1-\u30F6]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60))   // カタカナ→ひらがな
    .replace(/[\s、。，．,.!！?？「」『』（）()〜~ー\-・:：;；'"’”👍🎉✨]/g, '');
  const t = norm(text);
  if (!t || t.length > 15) return null;   // 長い感想などは判定しない
  const labels = ['A', 'B', 'C'];
  const q = String(quiz.question || '').replace(/\n/g, '');
  const hasLetter = L => new RegExp('(^|[^A-Z])' + L + '([^A-Z]|$)').test(t);
  const hit = i => {
    const c = norm(quiz.choices[i]);
    if (c && t.indexOf(c) >= 0) return true;
    if (q.indexOf('□') >= 0) { const full = norm(q.split('□').join(quiz.choices[i])); if (full && t.indexOf(full) >= 0) return true; }
    return hasLetter(labels[i]);
  };
  const ai = quiz.answer_index;
  const right = hit(ai);
  const wrong = quiz.choices.some((c, i) => i !== ai && hit(i));
  if (right && !wrong) return 'correct';
  if (wrong && !right) return 'wrong';
  return null;
}

/** 動作確認用：手動で実行するとコメントへの返信を1回だけ試す（結果は実行ログと status.json に出る）。 */
function testReplies() {
  PropertiesService.getScriptProperties().deleteProperty('reply_blocked_until');
  Logger.log(replyComments_());
  Logger.log(PropertiesService.getScriptProperties().getProperty('replies_log'));
  Logger.log(PropertiesService.getScriptProperties().getProperty('reply_error'));
  pushStatus();
}

// ---------- helpers ----------
function fetchJson_(url) {
  return JSON.parse(UrlFetchApp.fetch(url + '?t=' + Date.now()).getContentText());
}

function githubPut_(path, content, message) {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('GITHUB_TOKEN が未設定です');
  const url = 'https://api.github.com/repos/' + OWNER + '/' + REPO + '/contents/' + path;
  const headers = { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' };
  let res;
  for (let attempt = 0; attempt < 3; attempt++) {   // 連続実行や GitHub 側の一時エラー（409/5xx）は数秒おいてやり直す
    if (attempt) Utilities.sleep(3000 * attempt);
    const cur = UrlFetchApp.fetch(url, { headers: headers, muteHttpExceptions: true });
    const sha = cur.getResponseCode() === 200 ? JSON.parse(cur.getContentText()).sha : undefined;
    const body = {
      message: message,
      content: Utilities.base64Encode(content, Utilities.Charset.UTF_8),
      branch: 'main',
    };
    if (sha) body.sha = sha;
    res = UrlFetchApp.fetch(url, {
      method: 'put', headers: headers, contentType: 'application/json',
      payload: JSON.stringify(body), muteHttpExceptions: true,
    });
    const code = res.getResponseCode();
    if (code < 300 || (code !== 409 && code < 500)) break;
  }
  if (res.getResponseCode() >= 300) {
    throw new Error('GitHub への書き込みに失敗: ' + res.getResponseCode() + ' ' + res.getContentText().slice(0, 200));
  }
}
