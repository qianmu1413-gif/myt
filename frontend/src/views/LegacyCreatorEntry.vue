<template>
  <div class="legacy-entry-page">
    <section class="legacy-entry-hero">
      <div class="legacy-entry-copy">
        <span class="legacy-entry-eyebrow">创作台</span>
        <h1>进入创作台</h1>
        <p>
          保留原有创作界面，作为独立入口使用。
        </p>

        <div class="legacy-entry-actions">
          <a class="legacy-entry-primary" href="/legacy-creator">进入创作台</a>
          <button class="legacy-entry-secondary" type="button" @click="openCurrentStudio">返回当前内容工坊</button>
        </div>

        <ul class="legacy-entry-points">
          <li>
            <strong>熟悉布局</strong>
            <span>保留原有结构和创作节奏。</span>
          </li>
          <li>
            <strong>主站入口</strong>
            <span>已接入左侧导航。</span>
          </li>
          <li>
            <strong>独立页面</strong>
            <span>独立挂载，不影响当前页面。</span>
          </li>
        </ul>
      </div>

      <div class="legacy-entry-preview">
        <div class="legacy-entry-preview__topbar">
          <span></span>
          <span></span>
          <span></span>
          <small>创作台预览</small>
        </div>
        <div class="legacy-entry-preview__frame">
          <iframe src="/legacy-creator" title="创作台预览" loading="lazy"></iframe>
          <div class="legacy-entry-preview__mask">
            <a class="legacy-entry-preview__cta" href="/legacy-creator">点击进入完整页面</a>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()

const openCurrentStudio = () => {
  router.push('/content-studio?tab=hotspots')
}
</script>

<style scoped>
.legacy-entry-page {
  min-height: 100%;
  padding: 24px;
  background:
    radial-gradient(circle at top left, rgba(245, 100, 122, 0.08), transparent 32%),
    linear-gradient(180deg, #fbfcfe 0%, #f5f7fb 100%);
}

.legacy-entry-hero {
  min-height: calc(100vh - 48px);
  display: grid;
  grid-template-columns: minmax(340px, 460px) minmax(0, 1fr);
  gap: 28px;
  align-items: stretch;
}

.legacy-entry-copy,
.legacy-entry-preview {
  background: rgba(255, 255, 255, 0.82);
  border: 1px solid rgba(15, 23, 42, 0.06);
  border-radius: 28px;
  box-shadow: 0 24px 80px rgba(15, 23, 42, 0.06);
  backdrop-filter: blur(14px);
}

.legacy-entry-copy {
  padding: 32px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.legacy-entry-eyebrow {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  padding: 8px 12px;
  border-radius: 999px;
  background: rgba(239, 68, 68, 0.08);
  color: #dc2626;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.legacy-entry-copy h1 {
  margin: 0;
  font-size: clamp(34px, 4vw, 54px);
  line-height: 1.04;
  letter-spacing: -0.04em;
  color: #0f172a;
}

.legacy-entry-copy p {
  margin: 0;
  font-size: 16px;
  line-height: 1.8;
  color: #475569;
  max-width: 34ch;
}

.legacy-entry-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 8px;
}

.legacy-entry-primary,
.legacy-entry-secondary,
.legacy-entry-preview__cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 48px;
  padding: 0 22px;
  border-radius: 999px;
  font-size: 14px;
  font-weight: 700;
  text-decoration: none;
  transition: transform 0.18s ease, box-shadow 0.18s ease, background 0.18s ease, color 0.18s ease;
}

.legacy-entry-primary,
.legacy-entry-preview__cta {
  background: #101828;
  color: #fff;
  box-shadow: 0 16px 32px rgba(15, 23, 42, 0.18);
}

.legacy-entry-primary:hover,
.legacy-entry-preview__cta:hover {
  transform: translateY(-1px);
}

.legacy-entry-secondary {
  border: 1px solid rgba(15, 23, 42, 0.1);
  background: rgba(255, 255, 255, 0.9);
  color: #0f172a;
  cursor: pointer;
}

.legacy-entry-points {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 14px;
}

.legacy-entry-points li {
  display: grid;
  gap: 4px;
  padding-top: 14px;
  border-top: 1px solid rgba(15, 23, 42, 0.06);
}

.legacy-entry-points strong {
  font-size: 14px;
  color: #0f172a;
}

.legacy-entry-points span {
  font-size: 13px;
  line-height: 1.7;
  color: #64748b;
}

.legacy-entry-preview {
  padding: 16px;
  display: flex;
  flex-direction: column;
}

.legacy-entry-preview__topbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 14px;
}

.legacy-entry-preview__topbar span {
  width: 10px;
  height: 10px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.4);
}

.legacy-entry-preview__topbar small {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
}

.legacy-entry-preview__frame {
  position: relative;
  flex: 1;
  min-height: 720px;
  border-radius: 22px;
  overflow: hidden;
  background: #fff;
  border: 1px solid rgba(15, 23, 42, 0.06);
}

.legacy-entry-preview__frame iframe {
  width: 100%;
  height: 100%;
  border: 0;
  display: block;
  pointer-events: none;
}

.legacy-entry-preview__mask {
  position: absolute;
  inset: auto 24px 24px auto;
}

@media (max-width: 1280px) {
  .legacy-entry-hero {
    grid-template-columns: 1fr;
  }

  .legacy-entry-preview__frame {
    min-height: 560px;
  }
}

@media (max-width: 768px) {
  .legacy-entry-page {
    padding: 16px;
  }

  .legacy-entry-copy,
  .legacy-entry-preview {
    border-radius: 22px;
  }

  .legacy-entry-copy {
    padding: 24px;
  }

  .legacy-entry-preview__frame {
    min-height: 420px;
  }

  .legacy-entry-actions {
    flex-direction: column;
  }

  .legacy-entry-primary,
  .legacy-entry-secondary,
  .legacy-entry-preview__cta {
    width: 100%;
  }
}
</style>
