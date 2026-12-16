# nonebot-plugin-parser-lite 文档站

线上地址：<https://parser-docs.sokoko.org>

基于 [Next.js](https://nextjs.org) + [Fumadocs](https://fumadocs.dev)

```bash
cd docs
npm install
npm run dev      # http://localhost:5175
npm run build    # 静态导出到 out/
```

## 目录

| 路径                  | 说明                                                       |
| :-------------------- | :--------------------------------------------------------- |
| `content/docs/`       | 文档正文（MDX），侧边栏顺序由各目录的 `meta.json` 决定     |
| `app/(home)/page.tsx` | 首页                                                       |
| `lib/platforms.ts`    | 平台支持矩阵，首页与「支持的平台」页共用，新增平台时改这里 |
| `lib/site.ts`         | 站点名称、域名、仓库地址                                   |
| `lib/i18n.ts`         | Fumadocs 界面文案的中文翻译                                |
| `public/showcase/`    | 渲染效果示例图                                             |
