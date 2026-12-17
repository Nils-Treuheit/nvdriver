/* Temporary X11 outlines. No mode, focus, pointer, or GPU driver changes. */
#include <X11/Xlib.h>
#include <X11/extensions/Xrandr.h>
#include <X11/extensions/shape.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include <poll.h>
#include <string.h>
static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return t.tv_sec+t.tv_nsec/1e9;
}
int main(void) {
    Display *d=XOpenDisplay(NULL);
    if (!d) return 1;
    int a,b;
    if (!XShapeQueryExtension(d,&a,&b)) return 1;
    Window root=DefaultRootWindow(d);
    XRRScreenResources *r=XRRGetScreenResourcesCurrent(d,root);
    if (!r) return 1;
    XSetWindowAttributes attr={.override_redirect=True,.background_pixel=0x00ffff};
    for (int i=0;i<r->ncrtc;i++) {
        XRRCrtcInfo *c=XRRGetCrtcInfo(d,r,r->crtcs[i]);
        if (!c) continue;
        if (c->mode && c->width>16 && c->height>16) {
            unsigned w=c->width,h=c->height;
            printf("Outline %ux%u at %d,%d\n",w,h,c->x,c->y);
            XRectangle edges[]={{0,0,w,5},{0,5,5,h-10},{w-5,5,5,h-10},{0,h-5,w,5}};
            for(int j=0;j<4;j++) {
                XRectangle e=edges[j];
                Window line=XCreateWindow(d,root,c->x+e.x,c->y+e.y,e.width,e.height,
                    0,CopyFromParent,InputOutput,CopyFromParent,CWOverrideRedirect|CWBackPixel,&attr);
                XShapeCombineRectangles(d,line,ShapeInput,0,0,NULL,0,ShapeSet,Unsorted);
                XMapRaised(d,line);
            }
        }
        XRRFreeCrtcInfo(c);
    }
    XRRFreeScreenResources(r);
    Window focus,child,parent;
    int revert;
    XGetInputFocus(d,&focus,&revert);
    if (focus==None || focus==PointerRoot || focus==root) return 1;
    for (;;) {
        Window *kids=NULL;
        unsigned n=0;
        if (!XQueryTree(d,focus,&child,&parent,&kids,&n)) return 1;
        if (kids) XFree(kids);
        if (!parent || parent==root) break;
        focus=parent;
    }
    XSelectInput(d,focus,StructureNotifyMask);
    XSync(d,False);
    puts("Check cyan edges, then move this terminal continuously for 6 seconds.");
    fflush(stdout);
    int x=0,y=0,count=0;
    double begin=now(),first=0,last=0,worst=0;
    while (now()-begin<12) {
        struct pollfd p={ConnectionNumber(d),POLLIN,0};
        if (!XPending(d)) poll(&p,1,100);
        while (XPending(d)) {
            XEvent e;
            XNextEvent(d,&e);
            if (e.type!=ConfigureNotify) continue;
            if (count && x==e.xconfigure.x && y==e.xconfigure.y) continue;
            x=e.xconfigure.x; y=e.xconfigure.y;
            double t=now();
            if (!count) first=t;
            else if (t-last>worst) worst=t-last;
            last=t; count++;
        }
    }
    XCloseDisplay(d);
    if (last-first<2) puts("Insufficient movement for a rate.");
    else printf("Window position updates %.1f/s over %.2fs; largest gap %.0f ms (includes pauses)\n",
                (count-1)/(last-first),last-first,1000*worst);
    return 0;
}
