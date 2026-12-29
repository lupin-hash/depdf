// Regenerate windows/desktop/DePDF.ico with Node and the test browser.
const {chromium} = require('playwright-core');
const fs = require('node:fs');
(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
  try {
    const page = await browser.newPage();
    // Rasterize every Windows size directly from the supplied launcher artwork.
    const src = 'data:image/png;base64,'+fs.readFileSync('www/icons/icon-512.png').toString('base64');
    await page.setContent('<img src="'+src+'">');
    await page.evaluate(()=>document.images[0].decode());
    const sizes = [16,20,24,32,40,48,64,72,80,96,128,256];
    const frames = [];
    const header = Buffer.alloc(6+16*sizes.length);
    header.writeUInt16LE(1,2);
    header.writeUInt16LE(sizes.length,4);
    let offset=header.length;
    for (const size of sizes) {
      const png = Buffer.from(await page.evaluate(n => {
        const canvas = document.createElement('canvas');
        canvas.width=canvas.height=n;
        const ctx=canvas.getContext('2d');
        ctx.imageSmoothingQuality='high';
        ctx.drawImage(document.images[0],0,0,n,n);
        return canvas.toDataURL().split(',')[1];
      },size),'base64');
      const pos=6+16*frames.length;
      header[pos]=header[pos+1]=size%256;
      header.writeUInt16LE(1,pos+4);
      header.writeUInt16LE(32,pos+6);
      header.writeUInt32LE(png.length,pos+8);
      header.writeUInt32LE(offset,pos+12);
      offset+=png.length;
      frames.push(png);
    }
    fs.writeFileSync('windows/desktop/DePDF.ico',Buffer.concat([header,...frames]));
  } finally {await browser.close();}
})();
