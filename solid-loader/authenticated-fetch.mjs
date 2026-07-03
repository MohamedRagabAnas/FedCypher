import { readFile } from 'node:fs/promises';
import { Session } from '@inrupt/solid-client-authn-node';

function argument(name) {
  const index = process.argv.indexOf(`--${name}`);
  if (index < 0 || !process.argv[index + 1]) throw new Error(`Missing --${name}`);
  return process.argv[index + 1];
}

const url = argument('url');
const credentialsPath = argument('credentials');
const accept = argument('accept');
const credentials = JSON.parse(await readFile(credentialsPath, 'utf8'));
const session = new Session({ keepAlive: false });

try {
  await session.login({
    clientId: credentials.id,
    clientSecret: credentials.secret,
    oidcIssuer: credentials.oidcIssuer,
  });
  if (!session.info.isLoggedIn || session.info.webId !== credentials.webId) {
    throw new Error(`Authenticated WebID mismatch: ${session.info.webId ?? 'none'}`);
  }
  const response = await session.fetch(url, { headers: { accept } });
  const body = Buffer.from(await response.arrayBuffer());
  process.stdout.write(JSON.stringify({
    ok: response.ok,
    status: response.status,
    contentType: response.headers.get('content-type') ?? '',
    body: body.toString('base64'),
    webId: session.info.webId,
  }));
} finally {
  await session.logout();
}
