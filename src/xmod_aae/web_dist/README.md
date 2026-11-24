# 生产页面打包位置

发布构建把 ``web/dist`` 的内容拷到这里（``xmod_aae/web_dist/index.html``），
运行期由 ``xmod_aae.paths.web_dist_dir()`` 找到；``XMOD_AAE_WEB_DIST`` 环境变量
可覆盖。源码树开发期不拷：解析会回退到 ``<repo>/web/dist``。

拷贝与版本校验留到 P5 的正式打包/切换任务，本目录只固定位置。
