"""Persistent photographer community endpoints for Biblio."""
import base64, io, json, re
from http import HTTPStatus
from PIL import Image, UnidentifiedImageError

def make_photo_thumbnail(image_bytes, expected_mime):
    expected_format = {
        "image/jpeg": "JPEG",
        "image/png": "PNG",
        "image/webp": "WEBP",
    }.get(expected_mime)
    if not expected_format:
        return ""
    try:
        with Image.open(io.BytesIO(image_bytes)) as source:
            if source.format != expected_format:
                return ""
            width, height = source.size
            if width < 1 or height < 1 or width * height > 25_000_000:
                return ""
            source.verify()
        with Image.open(io.BytesIO(image_bytes)) as source:
            source.thumbnail((640, 640), Image.Resampling.LANCZOS)
            has_alpha = "A" in source.getbands()
            thumbnail = source.convert("RGBA" if has_alpha else "RGB")
            output = io.BytesIO()
            try:
                thumbnail.save(output, format="WEBP", quality=78, method=4)
                mime = "image/webp"
            except (OSError, ValueError):
                output = io.BytesIO()
                thumbnail.convert("RGB").save(output, format="JPEG", quality=80, optimize=True)
                mime = "image/jpeg"
            return "data:"+mime+";base64,"+base64.b64encode(output.getvalue()).decode("ascii")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return ""

def dispatch_photographers_api(h, db, method, path, query, error, mongo, next_id, now):
    root="/api/photographers"
    if path != root and not path.startswith(root+"/"): return None
    user = h.current_user_mongo(db) if mongo else h.current_user(db)
    def auth():
        return h.current_user_mongo(db, required=True) if mongo else h.current_user(db, required=True)
    def one(table, filt, sql, args=()):
        if mongo: return db[table].find_one(filt)
        row=db.execute(sql,args).fetchone()
        return dict(row) if row else None
    def many(table, filt, sql, args=(), sort=None, limit=60):
        if mongo:
            cur=db[table].find(filt)
            if sort: cur=cur.sort(sort)
            return list(cur.limit(limit))
        return [dict(x) for x in db.execute(sql,args).fetchall()]
    def profile(uid):
        return one("photographer_profiles",{"user_id":uid},"SELECT * FROM photographer_profiles WHERE user_id=?",(uid,))
    def person(uid):
        return one("users",{"id":uid},"SELECT id,display_name,avatar_url FROM users WHERE id=?",(uid,))
    def avatar_url_for(uid, value):
        return f"/api/users/{int(uid)}/avatar" if isinstance(value, str) and value.startswith("data:image/") else (value or "")
    def photos(uid, images=True):
        if mongo:
            rows=list(db.photographer_photos.find(
                {"user_id":uid,"status":"published"}, {"image_data":0,"thumbnail_data":0}
            ).sort("created_at",-1).limit(60))
            for x in rows:
                x.pop("_id",None)
                x["image_url"]="/api/photographers/photos/"+str(x["id"])+"/image?v="+str(x.get("updated_at") or x.get("created_at") or "1"); x["thumbnail_url"]="/api/photographers/photos/"+str(x["id"])+"/image?size=thumb&v="+str(x.get("updated_at") or x.get("created_at") or "1")
            return rows
        rows=many("photographer_photos",{},"SELECT id,user_id,album_id,title,description,category,tags_json,status,created_at,updated_at FROM photographer_photos WHERE user_id=? AND status='published' ORDER BY created_at DESC LIMIT 60",(uid,))
        for x in rows:
            x["tags"]=json.loads(x.pop("tags_json") or "[]")
            x["image_url"]="/api/photographers/photos/"+str(x["id"])+"/image?v="+str(x.get("updated_at") or x.get("created_at") or "1"); x["thumbnail_url"]="/api/photographers/photos/"+str(x["id"])+"/image?size=thumb&v="+str(x.get("updated_at") or x.get("created_at") or "1")
        return rows
    def counts(uid):
        if mongo: return db.photographer_photos.count_documents({"user_id":uid,"status":"published"}),db.photographer_follows.count_documents({"target_user_id":uid})
        return db.execute("SELECT COUNT(*) n FROM photographer_photos WHERE user_id=? AND status='published'",(uid,)).fetchone()["n"],db.execute("SELECT COUNT(*) n FROM photographer_follows WHERE target_user_id=?",(uid,)).fetchone()["n"]
    def following(uid):
        if not user:return False
        if mongo:return bool(db.photographer_follows.find_one({"user_id":user["id"],"target_user_id":uid}))
        return bool(db.execute("SELECT 1 FROM photographer_follows WHERE user_id=? AND target_user_id=?",(user["id"],uid)).fetchone())
    def public(p,u):
        u = dict(u)
        pc,fc=counts(u["id"])
        return {"user_id":u["id"],"display_name":u.get("display_name",""),"avatar_url":avatar_url_for(u["id"],u.get("avatar_url","")),"bio":p.get("bio",""),"specialty":p.get("specialty",""),"location":p.get("location",""),"website":p.get("website",""),"photo_count":pc,"follower_count":fc,"is_following":following(u["id"])}
    def clean(v,label,n,required=False):
        v=v.strip() if isinstance(v,str) else ""
        if required and not v: raise error(HTTPStatus.BAD_REQUEST,"Укажи "+label.lower()+".")
        if len(v)>n: raise error(HTTPStatus.BAD_REQUEST,label+": максимум "+str(n)+" символов.")
        return v
    if path==root+"/feed" and method=="GET":
        limit=min(60,max(1,int((query.get("limit") or ["24"])[0])))
        search=(query.get("q") or [""])[0].strip()[:100]
        random_feed=(query.get("random") or ["0"])[0]=="1"
        cursor_token=(query.get("cursor") or [""])[0].strip()
        cursor_created=None
        cursor_id=None
        if cursor_token and not random_feed:
            try:
                padded=cursor_token+"="*((4-len(cursor_token)%4)%4)
                cursor_created,cursor_id=json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
                cursor_id=int(cursor_id)
                if not isinstance(cursor_created,str): raise ValueError("invalid cursor")
            except (ValueError,TypeError,UnicodeDecodeError,json.JSONDecodeError):
                raise error(HTTPStatus.BAD_REQUEST,"Некорректный курсор фотоленты.")
        selector={"status":"published"}
        if search:
            pattern=re.escape(search)
            selector["$or"]=[
                {"title":{"$regex":pattern,"$options":"i"}},
                {"description":{"$regex":pattern,"$options":"i"}},
                {"category":{"$regex":pattern,"$options":"i"}},
                {"tags":{"$regex":pattern,"$options":"i"}},
            ]
        if mongo:
            total=db.photographer_photos.count_documents(selector)
            photo_selector=selector
            if cursor_created is not None:
                photo_selector={"$and":[selector,{"$or":[
                    {"created_at":{"$lt":cursor_created}},
                    {"created_at":cursor_created,"id":{"$lt":cursor_id}}
                ]}]}
            if random_feed:
                rows=list(db.photographer_photos.aggregate([
                    {"$match":selector},
                    {"$sample":{"size":limit}},
                    {"$project":{"image_data":0,"thumbnail_data":0}}
                ]))
            else:
                rows=list(db.photographer_photos.find(
                    photo_selector,{"image_data":0,"thumbnail_data":0}
                ).sort([("created_at",-1),("id",-1)]).limit(limit+1))
            has_more=not random_feed and len(rows)>limit
            rows=rows[:limit]
            photo_ids=[photo["id"] for photo in rows]
            user_ids=list({photo["user_id"] for photo in rows})
            authors={
                item["id"]:item for item in db.users.find(
                    {"id":{"$in":user_ids}},
                    {"id":1,"display_name":1,"avatar_url":1}
                )
            } if user_ids else {}
            profiles={
                item["user_id"]:item for item in db.photographer_profiles.find(
                    {"user_id":{"$in":user_ids}},
                    {"user_id":1,"specialty":1}
                )
            } if user_ids else {}
            like_counts={}
            favorite_counts={}
            liked=set()
            favorited=set()
            if photo_ids:
                for item in db.photographer_likes.find({"photo_id":{"$in":photo_ids}},{"photo_id":1,"user_id":1}):
                    pid=item["photo_id"]
                    like_counts[pid]=like_counts.get(pid,0)+1
                    if user and item.get("user_id")==user["id"]: liked.add(pid)
                for item in db.photographer_favorites.find({"photo_id":{"$in":photo_ids}},{"photo_id":1,"user_id":1}):
                    pid=item["photo_id"]
                    favorite_counts[pid]=favorite_counts.get(pid,0)+1
                    if user and item.get("user_id")==user["id"]: favorited.add(pid)
            result=[]
            for photo in rows:
                photo.pop("_id",None)
                photo["image_url"]="/api/photographers/photos/"+str(photo["id"])+"/image?v="+str(photo.get("updated_at") or photo.get("created_at") or "1"); photo["thumbnail_url"]="/api/photographers/photos/"+str(photo["id"])+"/image?size=thumb&v="+str(photo.get("updated_at") or photo.get("created_at") or "1")
                author=authors.get(photo["user_id"]) or {}
                photo["display_name"]=author.get("display_name","Участник")
                photo["avatar_url"]=avatar_url_for(photo["user_id"],author.get("avatar_url",""))
                photo["specialty"]=(profiles.get(photo["user_id"]) or {}).get("specialty","")
                photo["like_count"]=like_counts.get(photo["id"],0)
                photo["favorite_count"]=favorite_counts.get(photo["id"],0)
                photo["is_liked"]=photo["id"] in liked
                photo["is_favorite"]=photo["id"] in favorited
                result.append(photo)
        else:
            where="p.status='published'"
            search_args=[]
            if search:
                where+=" AND (p.title LIKE ? COLLATE NOCASE OR p.description LIKE ? COLLATE NOCASE OR p.category LIKE ? COLLATE NOCASE OR p.tags_json LIKE ? COLLATE NOCASE)"
                term="%"+search+"%"
                search_args=[term,term,term,term]
            total=db.execute("SELECT COUNT(*) n FROM photographer_photos p WHERE "+where,search_args).fetchone()["n"]
            page_where=where
            page_args=list(search_args)
            if cursor_created is not None:
                page_where+=" AND (p.created_at < ? OR (p.created_at = ? AND p.id < ?))"
                page_args.extend([cursor_created,cursor_created,cursor_id])
            ordering=" ORDER BY RANDOM()" if random_feed else " ORDER BY p.created_at DESC,p.id DESC"
            rows=db.execute(
                "SELECT p.id,p.user_id,p.album_id,p.title,p.description,p.category,p.tags_json,p.status,p.created_at,p.updated_at,"
                "u.display_name,u.avatar_url,COALESCE(pr.specialty,'') specialty,"
                "(SELECT COUNT(*) FROM photographer_likes l WHERE l.photo_id=p.id) like_count,"
                "(SELECT COUNT(*) FROM photographer_favorites f WHERE f.photo_id=p.id) favorite_count,"
                "EXISTS(SELECT 1 FROM photographer_likes l WHERE l.user_id=? AND l.photo_id=p.id) is_liked,"
                "EXISTS(SELECT 1 FROM photographer_favorites f WHERE f.user_id=? AND f.photo_id=p.id) is_favorite "
                "FROM photographer_photos p JOIN users u ON u.id=p.user_id "
                "LEFT JOIN photographer_profiles pr ON pr.user_id=p.user_id "
                "WHERE "+page_where+ordering+" LIMIT ?",
                (user["id"] if user else 0,user["id"] if user else 0,*page_args,limit+1)
            ).fetchall()
            has_more=not random_feed and len(rows)>limit
            rows=rows[:limit]
            result=[]
            for row in rows:
                photo=dict(row)
                photo["avatar_url"]=avatar_url_for(photo["user_id"],photo.get("avatar_url",""))
                photo["image_url"]="/api/photographers/photos/"+str(photo["id"])+"/image?v="+str(photo.get("updated_at") or photo.get("created_at") or "1"); photo["thumbnail_url"]="/api/photographers/photos/"+str(photo["id"])+"/image?size=thumb&v="+str(photo.get("updated_at") or photo.get("created_at") or "1")
                photo["tags"]=json.loads(photo.pop("tags_json") or "[]")
                photo["is_liked"]=bool(photo["is_liked"])
                photo["is_favorite"]=bool(photo["is_favorite"])
                result.append(photo)
        next_cursor=None
        if has_more and rows:
            last=rows[-1]
            created=last.get("created_at") if isinstance(last,dict) else last["created_at"]
            photo_id=last.get("id") if isinstance(last,dict) else last["id"]
            payload=json.dumps([created,int(photo_id)],separators=(",",":")).encode()
            next_cursor=base64.urlsafe_b64encode(payload).decode().rstrip("=")
        return {"photos":result,"total":total,"has_more":has_more,"next_cursor":next_cursor},HTTPStatus.OK,[]
    if path==root and method=="GET":
        limit=min(60,max(1,int((query.get("limit") or ["30"])[0])))
        if mongo:
            profiles=list(db.photographer_profiles.find({}).sort("updated_at",-1).limit(limit))
            user_ids=[p["user_id"] for p in profiles]
            users={x["id"]:x for x in db.users.find(
                {"id":{"$in":user_ids}},
                {"_id":0,"id":1,"display_name":1,"avatar_url":1}
            )} if user_ids else {}
            photo_counts={x["_id"]:int(x["count"]) for x in db.photographer_photos.aggregate([
                {"$match":{"user_id":{"$in":user_ids},"status":"published"}},
                {"$group":{"_id":"$user_id","count":{"$sum":1}}}
            ])} if user_ids else {}
            follower_counts={x["_id"]:int(x["count"]) for x in db.photographer_follows.aggregate([
                {"$match":{"target_user_id":{"$in":user_ids}}},
                {"$group":{"_id":"$target_user_id","count":{"$sum":1}}}
            ])} if user_ids else {}
            followed=set()
            if user and user_ids:
                followed={x["target_user_id"] for x in db.photographer_follows.find(
                    {"user_id":user["id"],"target_user_id":{"$in":user_ids}},
                    {"_id":0,"target_user_id":1}
                )}
            result=[]
            for p in profiles:
                u=users.get(p["user_id"])
                if not u: continue
                result.append({
                    "user_id":u["id"],"display_name":u.get("display_name",""),
                    "avatar_url":avatar_url_for(u["id"],u.get("avatar_url","")),"bio":p.get("bio",""),
                    "specialty":p.get("specialty",""),"location":p.get("location",""),
                    "website":p.get("website",""),"photo_count":photo_counts.get(u["id"],0),
                    "follower_count":follower_counts.get(u["id"],0),
                    "is_following":u["id"] in followed
                })
        else:
            viewer_id=user["id"] if user else 0
            rows=db.execute(
                "SELECT p.user_id,u.display_name,u.avatar_url,p.bio,p.specialty,p.location,p.website,"
                "(SELECT COUNT(*) FROM photographer_photos ph WHERE ph.user_id=p.user_id AND ph.status='published') photo_count,"
                "(SELECT COUNT(*) FROM photographer_follows pf WHERE pf.target_user_id=p.user_id) follower_count,"
                "EXISTS(SELECT 1 FROM photographer_follows vf WHERE vf.user_id=? AND vf.target_user_id=p.user_id) is_following "
                "FROM photographer_profiles p JOIN users u ON u.id=p.user_id "
                "ORDER BY p.updated_at DESC LIMIT ?",
                (viewer_id,limit)
            ).fetchall()
            result=[{
                "user_id":x["user_id"],"display_name":x["display_name"] or "",
                "avatar_url":avatar_url_for(x["user_id"],x["avatar_url"] or ""),"bio":x["bio"] or "",
                "specialty":x["specialty"] or "","location":x["location"] or "",
                "website":x["website"] or "","photo_count":x["photo_count"],
                "follower_count":x["follower_count"],"is_following":bool(x["is_following"])
            } for x in rows]
        return {"photographers":result},HTTPStatus.OK,[]
    if path==root+"/me" and method=="GET":
        u=auth(); p=profile(u["id"]) or {}
        return {"profile":public(p,u),"photos":photos(u["id"])},HTTPStatus.OK,[]
    if path==root+"/profile" and method in ("POST","PATCH","PUT"):
        u=auth(); d=h.read_json(); t=now()
        p={"user_id":u["id"],"bio":clean(d.get("bio",""),"Описание",500),"specialty":clean(d.get("specialty",""),"Специализация",80),"location":clean(d.get("location",""),"Город",80),"website":clean(d.get("website",""),"Сайт",180),"updated_at":t}
        if mongo: db.photographer_profiles.update_one({"user_id":u["id"]},{"$set":p,"$setOnInsert":{"created_at":t}},upsert=True)
        else: db.execute("INSERT INTO photographer_profiles(user_id,bio,specialty,location,website,created_at,updated_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET bio=excluded.bio,specialty=excluded.specialty,location=excluded.location,website=excluded.website,updated_at=excluded.updated_at",(u["id"],p["bio"],p["specialty"],p["location"],p["website"],t,t))
        return {"profile":public(p,u)},HTTPStatus.OK,[]
    m=re.fullmatch(root+r"/(\d+)",path)
    if m and method=="GET":
        uid=int(m.group(1)); p=profile(uid); u=person(uid)
        if not p or not u: raise error(HTTPStatus.NOT_FOUND,"Профиль фотографа не найден.")
        return {"profile":public(p,u),"photos":photos(uid)},HTTPStatus.OK,[]
    if path==root+"/photos" and method=="POST":
        u=auth(); d=h.read_json()
        title=clean(d.get("title"),"Название",100,True); desc=clean(d.get("description",""),"Описание",1200); cat=clean(d.get("category","Другое"),"Категория",40) or "Другое"
        image=d.get("image_data")
        if not isinstance(image,str) or len(image)>560000 or not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}",image): raise error(HTTPStatus.BAD_REQUEST,"Поддерживаются PNG, JPG и WebP размером до 400 КБ.")
        try: raw=base64.b64decode(image.split(",",1)[1],validate=True)
        except Exception: raise error(HTTPStatus.BAD_REQUEST,"Файл изображения повреждён.")
        if not raw or len(raw)>410000: raise error(HTTPStatus.BAD_REQUEST,"Размер фотографии не должен превышать 400 КБ.")
        declared_mime=image.split(";",1)[0][5:]
        thumbnail_data=make_photo_thumbnail(raw,declared_mime)
        if not thumbnail_data:
            raise error(HTTPStatus.BAD_REQUEST,"Файл не является корректным изображением PNG, JPG или WebP либо имеет слишком большое разрешение.")
        tags=d.get("tags",[])
        if not isinstance(tags,list) or len(tags)>12: raise error(HTTPStatus.BAD_REQUEST,"Можно добавить не более 12 тегов.")
        tags=[clean(x,"Тег",24,True) for x in tags]
        album_id=d.get("album_id")
        if album_id in ("",None):
            album_id=None
        else:
            if isinstance(album_id,bool):
                raise error(HTTPStatus.BAD_REQUEST,"Выбери корректный альбом.")
            try: album_id=int(album_id)
            except (TypeError,ValueError): raise error(HTTPStatus.BAD_REQUEST,"Выбери корректный альбом.")
            album=one("photographer_albums",{"id":album_id,"user_id":u["id"]},"SELECT id FROM photographer_albums WHERE id=? AND user_id=?",(album_id,u["id"]))
            if not album: raise error(HTTPStatus.NOT_FOUND,"Альбом не найден.")
        if not profile(u["id"]):
            p={"user_id":u["id"],"bio":"","specialty":"","location":"","website":"","created_at":now(),"updated_at":now()}
            if mongo: db.photographer_profiles.insert_one(p)
            else: db.execute("INSERT INTO photographer_profiles(user_id,bio,specialty,location,website,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",(u["id"],"","","","",p["created_at"],p["updated_at"]))
        t=now(); pid=next_id(db,"photographer_photos") if mongo else None
        if mongo:
            item={"id":pid,"user_id":u["id"],"title":title,"description":desc,"category":cat,"tags":tags,"image_data":image,"thumbnail_data":thumbnail_data,"album_id":album_id,"status":"published","created_at":t,"updated_at":t}; db.photographer_photos.insert_one(item); item.pop("_id",None); item.pop("image_data",None); item.pop("thumbnail_data",None); item["image_url"]="/api/photographers/photos/"+str(pid)+"/image?v="+str(t); item["thumbnail_url"]="/api/photographers/photos/"+str(pid)+"/image?size=thumb&v="+str(t)
        else:
            pid=db.execute("INSERT INTO photographer_photos(user_id,album_id,title,description,category,tags_json,image_data,thumbnail_data,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?, 'published',?,?)",(u["id"],album_id,title,desc,cat,json.dumps(tags,ensure_ascii=False),image,thumbnail_data,t,t)).lastrowid
            item={"id":pid,"user_id":u["id"],"album_id":album_id,"title":title,"description":desc,"category":cat,"tags":tags,"created_at":t,"image_url":"/api/photographers/photos/"+str(pid)+"/image?v="+str(t),"thumbnail_url":"/api/photographers/photos/"+str(pid)+"/image?size=thumb&v="+str(t)}
        return {"photo":item},HTTPStatus.CREATED,[]
    m=re.fullmatch(root+r"/photos/(\d+)",path)
    if m and method=="PATCH":
        u=auth(); pid=int(m.group(1))
        p=one("photographer_photos",{"id":pid},"SELECT * FROM photographer_photos WHERE id=?",(pid,))
        if not p: raise error(HTTPStatus.NOT_FOUND,"Публикация не найдена.")
        if p["user_id"]!=u["id"]: raise error(HTTPStatus.FORBIDDEN,"Изменить публикацию может только её автор.")
        d=h.read_json()
        title=clean(d.get("title",p.get("title","")),"Название",100,True)
        desc=clean(d.get("description",p.get("description","")),"Описание",1200)
        cat=clean(d.get("category",p.get("category","Другое")),"Категория",40) or "Другое"
        stored_tags=p.get("tags",[]) if mongo else json.loads(p.get("tags_json") or "[]")
        tags=d.get("tags",stored_tags)
        if not isinstance(tags,list) or len(tags)>12: raise error(HTTPStatus.BAD_REQUEST,"Можно добавить не более 12 тегов.")
        tags=[clean(x,"Тег",24,True) for x in tags]
        album_id=p.get("album_id")
        if "album_id" in d:
            album_id=d.get("album_id")
            if album_id in ("",None): album_id=None
            else:
                if isinstance(album_id,bool): raise error(HTTPStatus.BAD_REQUEST,"Выбери корректный альбом.")
                try: album_id=int(album_id)
                except (TypeError,ValueError): raise error(HTTPStatus.BAD_REQUEST,"Выбери корректный альбом.")
                album=one("photographer_albums",{"id":album_id,"user_id":u["id"]},"SELECT id FROM photographer_albums WHERE id=? AND user_id=?",(album_id,u["id"]))
                if not album: raise error(HTTPStatus.NOT_FOUND,"Альбом не найден.")
        updates={"title":title,"description":desc,"category":cat,"tags":tags,"album_id":album_id,"updated_at":now()}
        image=d.get("image_data")
        if image:
            if not isinstance(image,str) or len(image)>560000 or not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}",image):
                raise error(HTTPStatus.BAD_REQUEST,"Поддерживаются PNG, JPG и WebP размером до 400 КБ.")
            try: raw=base64.b64decode(image.split(",",1)[1],validate=True)
            except Exception: raise error(HTTPStatus.BAD_REQUEST,"Файл изображения повреждён.")
            if not raw or len(raw)>410000: raise error(HTTPStatus.BAD_REQUEST,"Размер фотографии не должен превышать 400 КБ.")
            thumbnail_data=make_photo_thumbnail(raw,image.split(";",1)[0][5:])
            if not thumbnail_data: raise error(HTTPStatus.BAD_REQUEST,"Файл не является корректным изображением PNG, JPG или WebP либо имеет слишком большое разрешение.")
            updates["image_data"]=image
            updates["thumbnail_data"]=thumbnail_data
        if mongo:
            db.photographer_photos.update_one({"id":pid,"user_id":u["id"]},{"$set":updates})
            item={**p,**updates}
        else:
            db.execute("UPDATE photographer_photos SET album_id=?,title=?,description=?,category=?,tags_json=?,image_data=COALESCE(?,image_data),thumbnail_data=COALESCE(?,thumbnail_data),updated_at=? WHERE id=? AND user_id=?",(album_id,title,desc,cat,json.dumps(tags,ensure_ascii=False),updates.get("image_data"),updates.get("thumbnail_data"),updates["updated_at"],pid,u["id"]))
            item={**p,**updates}
        item.pop("_id",None); item.pop("image_data",None); item.pop("thumbnail_data",None); item.pop("tags_json",None)
        item["image_url"]="/api/photographers/photos/"+str(pid)+"/image?v="+str(updates["updated_at"])
        item["thumbnail_url"]="/api/photographers/photos/"+str(pid)+"/image?size=thumb&v="+str(updates["updated_at"])
        return {"photo":item},HTTPStatus.OK,[]
    if m and method=="DELETE":
        u=auth(); pid=int(m.group(1)); p=one("photographer_photos",{"id":pid},"SELECT * FROM photographer_photos WHERE id=?",(pid,))
        if not p: raise error(HTTPStatus.NOT_FOUND,"Публикация не найдена.")
        if p["user_id"]!=u["id"]: raise error(HTTPStatus.FORBIDDEN,"Удалить публикацию может только её автор.")
        if mongo:
            db.photographer_photos.delete_one({"id":pid})
            for c in ("photographer_likes","photographer_favorites","photographer_comments"): db[c].delete_many({"photo_id":pid})
        else:
            for c in ("photographer_likes","photographer_favorites","photographer_comments"): db.execute("DELETE FROM "+c+" WHERE photo_id=?",(pid,))
            db.execute("DELETE FROM photographer_photos WHERE id=?",(pid,))
        return {"ok":True},HTTPStatus.OK,[]
    if path==root+"/albums" and method=="GET":
        uid=int((query.get("user_id") or [user["id"] if user else "0"])[0])
        if mongo:
            items=list(db.photographer_albums.find({"user_id":uid}).sort("updated_at",-1))
            album_ids=[a["id"] for a in items]
            counts={x["_id"]:int(x["count"]) for x in db.photographer_photos.aggregate([
                {"$match":{"album_id":{"$in":album_ids},"status":"published"}},
                {"$group":{"_id":"$album_id","count":{"$sum":1}}}
            ])} if album_ids else {}
            for a in items:
                a.pop("_id",None)
                a["photo_count"]=counts.get(a["id"],0)
        else: items=[dict(x) for x in db.execute("SELECT a.*,(SELECT COUNT(*) FROM photographer_photos p WHERE p.album_id=a.id) photo_count FROM photographer_albums a WHERE user_id=? ORDER BY updated_at DESC",(uid,)).fetchall()]
        return {"albums":items},HTTPStatus.OK,[]
    if path==root+"/albums" and method=="POST":
        u=auth(); d=h.read_json(); title=clean(d.get("title"),"Название альбома",80,True); desc=clean(d.get("description",""),"Описание",500); t=now(); aid=next_id(db,"photographer_albums") if mongo else None
        if mongo: db.photographer_albums.insert_one({"id":aid,"user_id":u["id"],"title":title,"description":desc,"created_at":t,"updated_at":t})
        else: aid=db.execute("INSERT INTO photographer_albums(user_id,title,description,created_at,updated_at) VALUES(?,?,?,?,?)",(u["id"],title,desc,t,t)).lastrowid
        return {"album":{"id":aid,"title":title,"description":desc,"photo_count":0}},HTTPStatus.CREATED,[]
    m=re.fullmatch(root+r"/albums/(\d+)",path)
    if m and method in ("PATCH","DELETE"):
        u=auth(); aid=int(m.group(1)); a=one("photographer_albums",{"id":aid},"SELECT * FROM photographer_albums WHERE id=?",(aid,))
        if not a: raise error(HTTPStatus.NOT_FOUND,"Альбом не найден.")
        if a["user_id"]!=u["id"]: raise error(HTTPStatus.FORBIDDEN,"Это не твой альбом.")
        if method=="DELETE":
            if mongo: db.photographer_photos.update_many({"album_id":aid},{"$set":{"album_id":None}}); db.photographer_albums.delete_one({"id":aid})
            else: db.execute("UPDATE photographer_photos SET album_id=NULL WHERE album_id=?",(aid,)); db.execute("DELETE FROM photographer_albums WHERE id=?",(aid,))
            return {"ok":True},HTTPStatus.OK,[]
        d=h.read_json(); title=clean(d.get("title"),"Название альбома",80,True); desc=clean(d.get("description",""),"Описание",500)
        if mongo: db.photographer_albums.update_one({"id":aid},{"$set":{"title":title,"description":desc,"updated_at":now()}})
        else: db.execute("UPDATE photographer_albums SET title=?,description=?,updated_at=? WHERE id=?",(title,desc,now(),aid))
        return {"ok":True},HTTPStatus.OK,[]
    m=re.fullmatch(root+r"/(\d+)/follow",path)
    if m and method=="POST":
        u=auth(); target=int(m.group(1))
        if target==u["id"] or not profile(target): raise error(HTTPStatus.BAD_REQUEST,"Нельзя подписаться на этот профиль.")
        key={"user_id":u["id"],"target_user_id":target}
        if mongo:
            found=db.photographer_follows.find_one(key)
            if found: db.photographer_follows.delete_one(key); active=False
            else: db.photographer_follows.insert_one({**key,"created_at":now()}); active=True
        else:
            found=db.execute("SELECT 1 FROM photographer_follows WHERE user_id=? AND target_user_id=?",(u["id"],target)).fetchone()
            if found: db.execute("DELETE FROM photographer_follows WHERE user_id=? AND target_user_id=?",(u["id"],target)); active=False
            else: db.execute("INSERT INTO photographer_follows(user_id,target_user_id,created_at) VALUES(?,?,?)",(u["id"],target,now())); active=True
        return {"is_following":active},HTTPStatus.OK,[]
    m=re.fullmatch(root+r"/photos/(\d+)/(like|favorite|comments)",path)
    if m:
        u=auth(); pid=int(m.group(1)); action=m.group(2)
        p=one("photographer_photos",{"id":pid,"status":"published"},"SELECT * FROM photographer_photos WHERE id=? AND status='published'",(pid,))
        if not p: raise error(HTTPStatus.NOT_FOUND,"Публикация не найдена.")
        if action in ("like","favorite") and method=="POST":
            table="photographer_likes" if action=="like" else "photographer_favorites"; key={"user_id":u["id"],"photo_id":pid}
            if mongo:
                c=db[table]; found=c.find_one(key)
                if found:c.delete_one(key);active=False
                else:c.insert_one({**key,"created_at":now()});active=True
                count=c.count_documents({"photo_id":pid})
            else:
                found=db.execute("SELECT 1 FROM "+table+" WHERE user_id=? AND photo_id=?",(u["id"],pid)).fetchone()
                if found:db.execute("DELETE FROM "+table+" WHERE user_id=? AND photo_id=?",(u["id"],pid));active=False
                else:db.execute("INSERT INTO "+table+"(user_id,photo_id,created_at) VALUES(?,?,?)",(u["id"],pid,now()));active=True
                count=db.execute("SELECT COUNT(*) n FROM "+table+" WHERE photo_id=?",(pid,)).fetchone()["n"]
            return {"active":active,"count":count},HTTPStatus.OK,[]
        if action=="comments" and method=="GET":
            if mongo:
                items=list(db.photographer_comments.find({"photo_id":pid}).sort("created_at",1).limit(100))
                for x in items:x.pop("_id",None);u2=person(x["user_id"]) or {};x["display_name"]=u2.get("display_name","Участник");x["avatar_url"]=avatar_url_for(x["user_id"],u2.get("avatar_url",""))
            else:
                items=[dict(x) for x in db.execute("SELECT c.*,u.display_name,u.avatar_url FROM photographer_comments c JOIN users u ON u.id=c.user_id WHERE photo_id=? ORDER BY created_at LIMIT 100",(pid,)).fetchall()]
                for item in items: item["avatar_url"]=avatar_url_for(item["user_id"],item.get("avatar_url",""))
            return {"comments":items},HTTPStatus.OK,[]
        if action=="comments" and method=="POST":
            body=clean(h.read_json().get("body"),"Комментарий",1000,True); t=now(); cid=next_id(db,"photographer_comments") if mongo else None
            if mongo:db.photographer_comments.insert_one({"id":cid,"photo_id":pid,"user_id":u["id"],"body":body,"created_at":t})
            else:cid=db.execute("INSERT INTO photographer_comments(photo_id,user_id,body,created_at) VALUES(?,?,?,?)",(pid,u["id"],body,t)).lastrowid
            return {"comment":{"id":cid,"photo_id":pid,"user_id":u["id"],"display_name":u["display_name"],"avatar_url":avatar_url_for(u["id"],u["avatar_url"] if "avatar_url" in u.keys() else ""),"body":body,"created_at":t}},HTTPStatus.CREATED,[]
    m=re.fullmatch(root+r"/photos/(\d+)/album",path)
    if m and method=="POST":
        u=auth(); pid=int(m.group(1)); d=h.read_json(); aid=d.get("album_id")
        if aid is not None:
            try: aid=int(aid)
            except (TypeError,ValueError): raise error(HTTPStatus.BAD_REQUEST,"Некорректный альбом.")
        p=one("photographer_photos",{"id":pid,"user_id":u["id"]},"SELECT * FROM photographer_photos WHERE id=? AND user_id=?",(pid,u["id"]))
        if not p: raise error(HTTPStatus.NOT_FOUND,"Публикация не найдена.")
        if aid is not None and not one("photographer_albums",{"id":aid,"user_id":u["id"]},"SELECT * FROM photographer_albums WHERE id=? AND user_id=?",(aid,u["id"])):
            raise error(HTTPStatus.NOT_FOUND,"Альбом не найден.")
        if mongo: db.photographer_photos.update_one({"id":pid},{"$set":{"album_id":aid,"updated_at":now()}})
        else: db.execute("UPDATE photographer_photos SET album_id=?,updated_at=? WHERE id=?",(aid,now(),pid))
        return {"ok":True},HTTPStatus.OK,[]
    raise error(HTTPStatus.NOT_FOUND,"Маршрут фотографов не найден.")
