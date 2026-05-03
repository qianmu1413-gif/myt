<template>
  <main class="premium-site">
    <header class="site-nav">
      <button type="button" class="brand" @click="scrollTop" aria-label="回到顶部">
        <span class="brand-symbol"></span>
        <span>魔云腾</span>
      </button>

      <nav class="nav-links" aria-label="页面导航">
        <a href="#product">产品</a>
        <a href="#value">能力</a>
        <a href="#contact">联系</a>
      </nav>

      <button type="button" class="nav-button" @click="goConsole">进入中台</button>
    </header>

    <section class="hero" id="top">
      <div class="hero-inner">
        <p class="hero-kicker">企业级云机运营中台</p>
        <h1>让云机运营更清晰。</h1>
        <p class="hero-copy">
          统一管理云机、账号、任务与投屏，让团队按同一套节奏交付。
        </p>

        <div class="hero-actions">
          <button type="button" @click="goConsole">进入运营中台</button>
          <a href="#product">查看产品</a>
        </div>
      </div>

      <figure id="product" class="product-shot" aria-label="魔云腾产品界面">
        <img src="/showcase/overview.png" alt="魔云腾运营中台界面" />
      </figure>
    </section>

    <section id="value" class="value-section">
      <div class="section-title">
        <span>核心能力</span>
        <h2>少一点分散，多一点确定。</h2>
      </div>

      <div class="value-list">
        <article v-for="item in values" :key="item.title">
          <strong>{{ item.title }}</strong>
          <p>{{ item.text }}</p>
        </article>
      </div>
    </section>

    <section class="image-section">
      <figure>
        <img src="/showcase/streaming.png" alt="魔云腾投屏墙界面" />
      </figure>
      <div>
        <span>实时接管</span>
        <h2>状态一眼可见，异常及时接管。</h2>
        <p>面向多设备、多账号、多批次团队，减少来回切换。</p>
      </div>
    </section>

    <section id="contact" class="final-section">
      <h2>进入正式运营。</h2>
      <div class="final-actions">
        <button type="button" @click="goConsole">进入中台</button>
        <a href="mailto:business@moyunteng.local">联系商务</a>
      </div>
    </section>
  </main>
</template>

<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()

const values = [
  {
    title: '资源统一',
    text: '云机、账号、席位和任务统一管理。'
  },
  {
    title: '过程清晰',
    text: '批量任务、异常状态和执行记录清晰可查。'
  },
  {
    title: '交付可追踪',
    text: '过程、结果和操作痕迹可追踪。'
  }
]

const goConsole = () => {
  router.push('/overview')
}

const scrollTop = () => {
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
</script>

<style scoped>
.premium-site {
  min-height: 100vh;
  color: #111111;
  background: #f5f2ec;
  font-family: Inter, 'SF Pro Display', 'PingFang SC', 'Microsoft YaHei', sans-serif;
}

.site-nav {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 20;
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  height: 76px;
  padding: 0 clamp(20px, 4vw, 64px);
  background: rgba(245, 242, 236, 0.74);
  border-bottom: 1px solid rgba(17, 17, 17, 0.08);
  backdrop-filter: blur(22px);
}

.brand,
.nav-button,
.hero-actions button,
.final-actions button {
  border: 0;
  cursor: pointer;
  font: inherit;
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  width: fit-content;
  color: #111111;
  background: transparent;
  font-size: 17px;
  font-weight: 900;
  letter-spacing: -0.03em;
}

.brand-symbol {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #111111;
  box-shadow: 12px 0 0 rgba(17, 17, 17, 0.2);
}

.nav-links {
  display: flex;
  align-items: center;
  gap: 34px;
  color: rgba(17, 17, 17, 0.56);
  font-size: 14px;
}

.nav-links a,
.hero-actions a,
.final-actions a {
  color: inherit;
  text-decoration: none;
}

.nav-links a:hover {
  color: #111111;
}

.nav-button {
  justify-self: end;
  height: 42px;
  padding: 0 18px;
  border-radius: 999px;
  color: #f8f5ef;
  background: #111111;
  font-size: 14px;
  font-weight: 800;
}

.hero {
  min-height: 100svh;
  padding: 132px clamp(20px, 4vw, 64px) 80px;
  overflow: hidden;
  background:
    radial-gradient(circle at 70% 16%, rgba(255, 255, 255, 0.9), transparent 26%),
    linear-gradient(180deg, #f5f2ec 0%, #ebe5da 100%);
}

.hero-inner {
  max-width: 1180px;
  margin: 0 auto;
  text-align: center;
}

.hero-kicker {
  margin: 0;
  color: rgba(17, 17, 17, 0.52);
  font-size: 15px;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.hero h1 {
  margin: 24px auto 0;
  max-width: 980px;
  font-size: clamp(64px, 10vw, 148px);
  line-height: 0.92;
  letter-spacing: -0.1em;
  font-weight: 950;
}

.hero-copy {
  max-width: 760px;
  margin: 30px auto 0;
  color: rgba(17, 17, 17, 0.62);
  font-size: clamp(17px, 1.5vw, 22px);
  line-height: 1.82;
}

.hero-actions,
.final-actions {
  display: flex;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 34px;
}

.hero-actions button,
.hero-actions a,
.final-actions button,
.final-actions a {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 48px;
  padding: 0 22px;
  border-radius: 999px;
  font-size: 15px;
  font-weight: 850;
}

.hero-actions button,
.final-actions button {
  color: #f8f5ef;
  background: #111111;
}

.hero-actions a,
.final-actions a {
  color: #111111;
  border: 1px solid rgba(17, 17, 17, 0.14);
  background: rgba(255, 255, 255, 0.34);
}

.product-shot {
  position: relative;
  max-width: 1380px;
  margin: clamp(58px, 7vw, 92px) auto 0;
}

.product-shot::before {
  content: '';
  position: absolute;
  inset: 28px 5% -18px;
  z-index: 0;
  border-radius: 32px;
  background: rgba(17, 17, 17, 0.14);
  filter: blur(28px);
}

.product-shot img {
  position: relative;
  z-index: 1;
  display: block;
  width: 100%;
  border-radius: 28px;
  border: 1px solid rgba(17, 17, 17, 0.14);
  box-shadow: 0 44px 110px rgba(17, 17, 17, 0.18);
}

.value-section {
  padding: clamp(90px, 11vw, 160px) clamp(20px, 4vw, 64px);
  background: #111111;
  color: #f5f2ec;
}

.section-title {
  display: grid;
  grid-template-columns: minmax(160px, 0.26fr) minmax(0, 1fr);
  gap: clamp(28px, 5vw, 80px);
  align-items: start;
  max-width: 1320px;
  margin: 0 auto;
}

.section-title span,
.image-section span {
  color: rgba(245, 242, 236, 0.5);
  font-size: 14px;
  font-weight: 850;
}

.section-title h2,
.image-section h2,
.final-section h2 {
  margin: 0;
  font-size: clamp(38px, 6vw, 86px);
  line-height: 1.02;
  letter-spacing: -0.08em;
  font-weight: 950;
}

.value-list {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  max-width: 1320px;
  margin: clamp(54px, 7vw, 88px) auto 0;
  border-top: 1px solid rgba(245, 242, 236, 0.18);
}

.value-list article {
  padding: 28px 28px 0 0;
  border-top: 0;
}

.value-list strong {
  display: block;
  font-size: 24px;
  letter-spacing: -0.04em;
}

.value-list p {
  margin: 18px 0 0;
  color: rgba(245, 242, 236, 0.62);
  font-size: 16px;
  line-height: 1.85;
}

.image-section {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(320px, 0.62fr);
  gap: clamp(34px, 5vw, 80px);
  align-items: center;
  padding: clamp(90px, 11vw, 160px) clamp(20px, 4vw, 64px);
  background: #f5f2ec;
}

.image-section figure {
  margin: 0;
}

.image-section img {
  display: block;
  width: 100%;
  border-radius: 26px;
  border: 1px solid rgba(17, 17, 17, 0.12);
  box-shadow: 0 38px 100px rgba(17, 17, 17, 0.16);
}

.image-section span {
  color: rgba(17, 17, 17, 0.46);
}

.image-section p {
  margin: 24px 0 0;
  color: rgba(17, 17, 17, 0.6);
  font-size: 17px;
  line-height: 1.85;
}

.final-section {
  padding: clamp(88px, 10vw, 150px) clamp(20px, 4vw, 64px);
  text-align: center;
  background: #e9e2d6;
}

.final-section h2 {
  max-width: 920px;
  margin: 0 auto;
}

@media (max-width: 960px) {
  .site-nav {
    grid-template-columns: 1fr auto;
  }

  .nav-links {
    display: none;
  }

  .section-title,
  .image-section {
    grid-template-columns: 1fr;
  }

  .value-list {
    grid-template-columns: 1fr;
    gap: 34px;
  }
}

@media (max-width: 640px) {
  .site-nav {
    height: 68px;
    padding: 0 16px;
  }

  .nav-button {
    height: 38px;
    padding: 0 14px;
    font-size: 13px;
  }

  .hero {
    padding: 110px 16px 64px;
  }

  .hero h1 {
    font-size: clamp(54px, 18vw, 80px);
  }

  .hero-actions button,
  .hero-actions a,
  .final-actions button,
  .final-actions a {
    width: 100%;
  }

  .product-shot img,
  .image-section img {
    border-radius: 18px;
  }

  .value-section,
  .image-section,
  .final-section {
    padding-left: 16px;
    padding-right: 16px;
  }
}
</style>
