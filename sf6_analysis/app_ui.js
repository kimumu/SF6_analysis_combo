import {createReviews} from './app_reviews.js';

const token = document.querySelector('meta[name="sf6-token"]').content;

async function api(path, method = 'GET', body) {
  const response = await fetch(path, {
    method,
    headers: {'X-SF6-Token': token, 'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const result = await response.json();
    throw Error(result.error || '処理に失敗しました。');
  }
  return response;
}

const reviews = createReviews({api, token});
const quit = document.getElementById('quit');
quit.onclick = async () => {
  quit.disabled = true;
  try {
    await api('/api/quit', 'POST');
    reviews.stop();
    document.getElementById('reviews').inert = true;
    quit.textContent = '終了しました。このタブを閉じてください。';
  } catch (error) {
    quit.disabled = false;
    const status = document.getElementById('rvStatus');
    status.textContent = error.message;
    status.hidden = false;
  }
};
