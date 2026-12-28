const http = require('http');

const pipe = process.env.VERGE_PIPE;
// Never run at startup. The operator must specify their own selector names.
const group = process.env.TANG_AI_GROUP;
const node = process.env.TANG_AI_NODE;
const fallbackGroup = process.env.TANG_FALLBACK_GROUP;
const directGroups = (process.env.TANG_DIRECT_GROUPS || '').split(',').filter(Boolean);
if (process.env.TANG_MANUAL_NETWORK !== 'yes' || !group || !node || !fallbackGroup) {
  console.log('Local routing helper disabled');
  process.exit(0);
}
if (!pipe) {
  console.log('[clash] VERGE_PIPE is missing; skip AI node setup');
  process.exit(1);
}

function clashRequest(method, path, body) {
  return new Promise((resolve, reject) => {
    const data = body ? JSON.stringify(body) : null;
    const headers = { Host: 'localhost' };
    if (data) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = Buffer.byteLength(data);
    }
    const request = http.request(
      { socketPath: pipe, path, method, headers },
      (response) => {
        let text = '';
        response.setEncoding('utf8');
        response.on('data', (chunk) => (text += chunk));
        response.on('end', () =>
          resolve({ status: response.statusCode, body: text })
        );
      }
    );
    request.on('error', reject);
    if (data) request.write(data);
    request.end();
  });
}

(async () => {
  try {
    const tun = await clashRequest('PATCH', '/configs', {
      mode: 'rule',
      tun: { enable: false },
    });
    if (tun.status !== 204 && tun.status !== 200) {
      console.log(`[clash] enable TUN returned HTTP ${tun.status}`);
    }
    const result = await clashRequest(
      'PUT',
      '/proxies/' + encodeURIComponent(group),
      { name: node }
    );
    if (result.status !== 204) {
      console.log(`[clash] AI node setup returned HTTP ${result.status}`);
    }
    const fallback = await clashRequest(
      'PUT',
      '/proxies/' + encodeURIComponent(fallbackGroup),
      { name: node }
    );
    if (fallback.status !== 204) {
      console.log(`[clash] set ${fallbackGroup} returned HTTP ${fallback.status}`);
    }
    for (const name of directGroups) {
      const response = await clashRequest(
        'PUT',
        '/proxies/' + encodeURIComponent(name),
        { name: 'DIRECT' }
      );
      if (response.status !== 204) {
        console.log(`[clash] set ${name} DIRECT returned HTTP ${response.status}`);
      }
    }
    console.log(`[clash] TUN off; AI + fallback -> ${node}; game groups -> DIRECT`);
    process.exit(result.status === 204 ? 0 : 1);
  } catch (error) {
    console.log(`[clash] AI node setup error: ${error.message}`);
    process.exit(1);
  }
})();
