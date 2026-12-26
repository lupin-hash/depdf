const { execFileSync } = require('node:child_process');
const { createHash, verify } = require('node:crypto');
const { readFileSync } = require('node:fs');

const installer = 'DePDF-Setup.exe';
const gh = (...args) => execFileSync('gh', args, { encoding: 'utf8' });

function verifiedDigest() {
  const xml = readFileSync('windows/desktop/update-public.xml', 'utf8');
  const field = name => Buffer.from(xml.split('<' + name + '>')[1].split('<')[0], 'base64').toString('base64url');
  const key = { format: 'jwk', key: { kty: 'RSA', n: field('Modulus'), e: field('Exponent') } };
  const manifest = readFileSync('dist/desktop.txt', 'utf8').trim();
  const digest = createHash('sha256').update(readFileSync('dist/' + installer)).digest('hex');
  const parts = /^(\d+\.\d+\.\d+\.\d+) ([A-F0-9]{64}) ([A-Za-z0-9+/]+=*)$/.exec(manifest);
  if (!parts || parts[2] !== digest.toUpperCase() ||
      !verify('sha256', Buffer.from(parts[1] + ' ' + parts[2]), key, Buffer.from(parts[3], 'base64'))) {
    throw new Error('Windows installer or signed manifest failed verification');
  }
  console.log('Verified Windows ' + parts[1]);
  return 'sha256:' + digest;
}

function androidTag(release) {
  const match = /^v?(\d+\.\d+\.\d+)$/.exec(release.tag_name);
  if (!match || release.draft || release.prerelease ||
      !release.assets.some(a => a.name === 'DePDF-' + match[1] + '.apk' && a.state === 'uploaded')) {
    throw new Error('Latest must contain a published versioned Android APK');
  }
  return release.tag_name;
}

if (require.main === module) {
  const mode = process.argv[2];
  if (mode === 'prepare') {
    gh('release', 'download', 'windows-desktop', '-p', installer, '-p', 'desktop.txt', '-D', 'dist', '--clobber');
    verifiedDigest();
  } else if (mode === 'sync') {
    const digest = verifiedDigest();
    const release = JSON.parse(gh('api', 'repos/{owner}/{repo}/releases/latest'));
    const tag = androidTag(release);
    if (!release.assets.some(a => a.name === installer && a.state === 'uploaded' && a.digest === digest)) {
      gh('release', 'upload', tag, 'dist/' + installer, '--clobber');
    }
  } else {
    throw new Error('Expected prepare or sync');
  }
}

module.exports = { androidTag, verifiedDigest };
