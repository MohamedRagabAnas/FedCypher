import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { Session } from '@inrupt/solid-client-authn-node';

const baseUrl = process.env.SOLID_BASE_URL ?? 'http://localhost:3000/';
const root = resolve(import.meta.dirname, '..');
const accounts = [
  {
    name: 'alice',
    email: 'alice@fedcypher.test',
    password: 'alice-benchmark-password',
    webId: `${baseUrl}alice/profile/card#me`,
  },
  {
    name: 'bob',
    email: 'bob@fedcypher.test',
    password: 'bob-benchmark-password',
    webId: `${baseUrl}bob/profile/card#me`,
  },
];
const researcher = {
  name: 'researcher',
  email: 'researcher@fedcypher.test',
  password: 'researcher-benchmark-password',
  webId: `${baseUrl}researcher/profile/card#me`,
};
const resources = [
  { name: 'social.ttl', contentType: 'text/turtle' },
  { name: 'medical.ttl', contentType: 'text/turtle' },
  { name: 'activity.ttl', contentType: 'text/turtle' },
  { name: 'graph.json', contentType: 'application/json' },
];

async function accountControls(authorization) {
  const headers = authorization
    ? { authorization: `CSS-Account-Token ${authorization}` }
    : {};
  const response = await fetch(new URL('.account/', baseUrl), { headers });
  if (!response.ok) throw new Error(`Account controls: HTTP ${response.status}`);
  return (await response.json()).controls;
}

async function createCredentials(account) {
  let controls = await accountControls();
  const login = await fetch(controls.password.login, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email: account.email, password: account.password }),
  });
  if (!login.ok) throw new Error(`${account.name} login: HTTP ${login.status} ${await login.text()}`);
  const { authorization } = await login.json();
  controls = await accountControls(authorization);
  const created = await fetch(controls.account.clientCredentials, {
    method: 'POST',
    headers: {
      authorization: `CSS-Account-Token ${authorization}`,
      'content-type': 'application/json',
    },
    body: JSON.stringify({ name: `fedcypher-${Date.now()}`, webId: account.webId }),
  });
  if (!created.ok) {
    throw new Error(`${account.name} credentials: HTTP ${created.status} ${await created.text()}`);
  }
  return created.json();
}

async function put(session, url, body, contentType) {
  const response = await session.fetch(url, {
    method: 'PUT',
    headers: { 'content-type': contentType },
    body,
  });
  if (!response.ok) throw new Error(`PUT ${url}: HTTP ${response.status} ${await response.text()}`);
}

async function seed(account) {
  const credentials = await createCredentials(account);
  const session = new Session({ keepAlive: false });
  await session.login({
    clientId: credentials.id,
    clientSecret: credentials.secret,
    oidcIssuer: baseUrl,
  });
  if (!session.info.isLoggedIn) throw new Error(`Solid-OIDC login failed for ${account.name}`);

  for (const resource of resources) {
    const resourceUrl = `${baseUrl}${account.name}/public/${resource.name}`;
    const body = await readFile(
      resolve(root, `solid/seed/${account.name}/${resource.name}`), 'utf8'
    );
    const aclUrl = `${resourceUrl}.acl`;
    const acl = `@prefix acl: <http://www.w3.org/ns/auth/acl#> .

<#owner> a acl:Authorization;
  acl:accessTo <${resourceUrl}>;
  acl:agent <${account.webId}>;
  acl:mode acl:Read, acl:Write, acl:Control.

<#researcher> a acl:Authorization;
  acl:accessTo <${resourceUrl}>;
  acl:agent <${researcher.webId}>;
  acl:mode acl:Read.
`;
    // Existing resources already have an owner-control ACL, so update that
    // first. New resources inherit owner access until their ACL is created.
    const existing = await session.fetch(resourceUrl, { method: 'HEAD' });
    if (existing.ok) {
      await put(session, aclUrl, acl, 'text/turtle');
      await put(session, resourceUrl, body, resource.contentType);
    } else {
      await put(session, resourceUrl, body, resource.contentType);
      await put(session, aclUrl, acl, 'text/turtle');
    }
    console.log(`Seeded private Pod resource: ${resourceUrl}`);
  }
  await session.logout();
}

for (const account of accounts) await seed(account);

const researcherCredentials = await createCredentials(researcher);
const runtimeDir = resolve(root, 'solid-loader/runtime');
await mkdir(runtimeDir, { recursive: true });
await writeFile(
  resolve(runtimeDir, 'researcher-credentials.json'),
  JSON.stringify({
    id: researcherCredentials.id,
    secret: researcherCredentials.secret,
    oidcIssuer: baseUrl,
    webId: researcher.webId,
  }, null, 2),
  { mode: 0o600 },
);
console.log(`Created search credentials for: ${researcher.webId}`);
