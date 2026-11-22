import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { captureToken } from './api/client'

// 首次加载吸收 run.py 拼在 URL 上的一次性 token
captureToken()

const app = createApp(App)
app.use(createPinia())
app.mount('#app')
