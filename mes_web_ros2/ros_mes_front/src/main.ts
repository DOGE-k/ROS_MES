//前端入口
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
// 注意：全局设计系统必须在 Element Plus 样式之后引入，才能覆盖其主题变量
import './style.css'
import App from './App.vue'
import router from './router'
import { createPinia } from 'pinia'
import { useUserStore } from './stores/user'

const pinia = createPinia()
const app = createApp(App).use(pinia)
const user = useUserStore(pinia)
let switching = false
const checkIdentity = () => {
  if (switching || user.matchesStorage()) return
  switching = true
  user.clearMemory()
  // 销毁旧页所有组件和连接，不沿用带会话参数的地址。
  window.location.replace('/login')
}
window.addEventListener('storage', checkIdentity)
window.addEventListener('pageshow', checkIdentity)
window.addEventListener('focus', checkIdentity)
document.addEventListener('visibilitychange', checkIdentity)
app.use(router).use(ElementPlus).mount('#app')
