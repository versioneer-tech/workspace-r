const s3 = {
  name: 'primary', type: 's3', ready: true,
  secret_ref: { name: 'ws-alice-s3', namespace: 'workspace' },
  endpoint: 'https://s3.example.org', region: 'demo',
  credentials: { AWS_ACCESS_KEY_ID: 'demo-access-key', AWS_SECRET_ACCESS_KEY: 'demo-secret-key' },
};

export const workspaceData = {
  name: 'ws-alice', version: '1', status: 'ready',
  storage: {
    available: true,
    buckets: [{ name: 'ws-alice', discoverable: true, lifecycle_rules: [] }],
    bucket_access_requests: [],
  },
  datalab: {
    available: true,
    data: { enabled: true, ready: true, read_only: false, url: 'https://data.example.org/' },
    resource_version: '1',
    exports: [
      { name: 'imagery', public: false, ready: true, state: 'ready',
        http: { ready: true, share_url: 'https://data.example.org/share/imagery/', catalog_url: 'https://data.example.org/api/public/catalog/imagery' },
        s3: { ready: true, endpoint_url: 'https://data.example.org', bucket: 'imagery', region: 'demo', signing_id: 'ws-alice.s3.imagery' } },
      { name: 'public-data', public: true, ready: true, state: 'ready',
        http: { ready: true, share_url: 'https://data.example.org/share/public-data/' },
        s3: { ready: true, endpoint_url: 'https://data.example.org', bucket: 'public-data', region: 'demo' } },
    ],
    available_store_types: ['database', 'cache'],
    memberships: [{ member: 'alice', role: 'owner' }],
    stores: [{ name: 'pg0', type: 'database', instance: 'pg0', names: ['analytics'] }],
    connections: [s3, {
      name: 'pg0', type: 'postgres', ready: true,
      secret_ref: { name: 'ws-alice-postgres', namespace: 'workspace' },
      endpoint: 'postgres.example.org:5432',
      credentials: { user: 'demo', password: 'demo-password' },
    }, {
      name: 'registry', type: 'registry', ready: true, endpoint: 'https://registry.example.org',
      credentials: { username: 'demo', password: 'demo-registry-password' },
    }],
    oauth2: [{ name: 'ws-alice', type: 'client', ready: true, issuer_url: 'https://iam.example.org/realms/workspaces',
      credentials: { clientSecret: 'demo-client-value' } }],
  },
  user: {
    name: 'alice',
    permissions: [
      'VIEW_BUCKETS', 'VIEW_CONNECTION_CREDENTIALS',
      'VIEW_MEMBERS', 'VIEW_STORES',
      'VIEW_EXPORTS', 'VIEW_OAUTH2_CREDENTIALS',
      'MANAGE_BUCKETS', 'MANAGE_MEMBERS', 'MANAGE_STORES',
      'MANAGE_EXPORTS',
    ],
  },
};

export const endpointsData = [];
