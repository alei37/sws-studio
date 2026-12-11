import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './views/AppShell.vue'
import './styles/main.css'

createApp(App).use(createPinia()).mount('#app')
